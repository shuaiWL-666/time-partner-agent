"""Isolated, offline Transformers inference. Released from memory after each job."""
import json
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent
MODEL = ROOT / '.local/hf-models/GLM-OCR'
PROMPTS = {'文字': 'Text Recognition:', '表格': 'Table Recognition:', '公式': 'Formula Recognition:'}


def write_json(path, data):
    temp = path.with_suffix('.tmp')
    temp.write_text(json.dumps(data, ensure_ascii=False, indent=2))
    temp.replace(path)


def page_image(path, page):
    from PIL import Image, ImageOps
    if path.suffix == '.pdf':
        import pypdfium2 as pdfium
        with pdfium.PdfDocument(path) as doc:
            sheet = doc[page - 1]
            scale = min(2.5, 1600 / max(sheet.get_size()))
            bitmap = sheet.render(scale=scale)
            image = bitmap.to_pil().copy().convert('RGB')
            bitmap.close()
            sheet.close()
    else:
        with Image.open(path) as source:
            image = ImageOps.exif_transpose(source).convert('RGB')
    image.thumbnail((1600, 1600))
    return image


def main(job):
    started = time.monotonic()
    request = json.loads((job / 'request.json').read_text())
    result = {'id': job.name, 'name': request['name'], 'task': request['task'],
              'model': 'zai-org/GLM-OCR', 'pages': [], 'status': 'loading'}
    output = job / 'result.json'
    write_json(output, result)
    try:
        import torch
        import transformers
        from transformers import AutoProcessor, GlmOcrForConditionalGeneration
        torch.set_num_threads(4)
        device = 'mps' if torch.backends.mps.is_available() else 'cpu'
        dtype = torch.float16 if device == 'mps' else torch.float32
        result.update(device=device, torch=torch.__version__, transformers=transformers.__version__)
        processor = AutoProcessor.from_pretrained(MODEL, local_files_only=True, trust_remote_code=False)
        model = GlmOcrForConditionalGeneration.from_pretrained(
            MODEL, dtype=dtype, local_files_only=True, trust_remote_code=False,
            attn_implementation='sdpa').to(device).eval()
        result['load_seconds'] = round(time.monotonic() - started, 2)
        for page in request['pages']:
            result.update(status='recognizing', current_page=page)
            write_json(output, result)
            page_start = time.monotonic()
            image = page_image(job / request['input_file'], page)
            messages = [{'role': 'user', 'content': [
                {'type': 'image'}, {'type': 'text', 'text': PROMPTS[request['task']]}]}]
            prompt = processor.apply_chat_template(messages, tokenize=False, add_generation_prompt=True)
            inputs = processor(text=prompt, images=image, return_tensors='pt')
            inputs = {k: v.to(device=device, dtype=dtype) if v.is_floating_point() else v.to(device)
                      for k, v in inputs.items()}
            input_tokens = inputs['input_ids'].shape[-1]
            with torch.inference_mode():
                ids = model.generate(**inputs, max_new_tokens=request['max_tokens'],
                                     max_time=180, do_sample=False)
            generated = ids[0, input_tokens:]
            eos = model.generation_config.eos_token_id
            eos = eos if isinstance(eos, list) else [eos]
            complete = bool(len(generated)) and generated[-1].item() in eos
            text = processor.decode(generated, skip_special_tokens=True).strip()
            result['pages'].append({'page': page, 'text': text,
                                    'status': 'success' if complete and text else 'incomplete',
                                    'input_tokens': input_tokens, 'output_tokens': len(generated),
                                    'elapsed_seconds': round(time.monotonic() - page_start, 2)})
            write_json(output, result)
        result['status'] = 'success' if all(p['status'] == 'success' for p in result['pages']) else 'incomplete'
    except Exception as error:
        result.update(status='error', error_type=type(error).__name__, error=str(error)[:1200])
        import traceback
        traceback.print_exc()
    finally:
        result['elapsed_seconds'] = round(time.monotonic() - started, 2)
        write_json(output, result)
    return 0 if result['status'] in {'success', 'incomplete'} else 1


if __name__ == '__main__':
    sys.exit(main(Path(sys.argv[1]).resolve()))
