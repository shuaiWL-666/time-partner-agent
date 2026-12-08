"""Install a local, re-render-safe drag/resize controller for the Agent window."""
from time_partner.paths import PROJECT_ROOT
from pathlib import Path
import json
import streamlit.components.v1 as components


def mount():
    script=(PROJECT_ROOT/'assets/floating-agent.js').read_text()
    # Run the controller in the parent document's JS realm. A component iframe
    # can be destroyed on a Streamlit rerun; its event listeners then go inert.
    source=json.dumps(script).replace('</','<\\/')
    components.html('<script>const d=window.parent.document;const s=d.createElement("script");s.textContent='+source+';d.head.appendChild(s);s.remove();</script>',height=0,width=0)
