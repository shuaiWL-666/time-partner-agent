import Foundation
import Security

// Secrets enter through stdin and leave only through the captured parent pipe.
func emit(_ value: [String: Any]) {
    let data = try! JSONSerialization.data(withJSONObject: value)
    FileHandle.standardOutput.write(data)
}
let input = FileHandle.standardInput.readDataToEndOfFile()
guard let request = try? JSONSerialization.jsonObject(with: input) as? [String: String],
      let account = request["account"], !account.isEmpty else {
    emit(["error": "invalid_request"]); exit(1)
}
let query: [String: Any] = [kSecClass as String: kSecClassGenericPassword,
    kSecAttrService as String: "local.chatbox.model-credentials",
    kSecAttrAccount as String: account]
var status: OSStatus = errSecParam
switch request["action"] {
case "get":
    var lookup=query
    lookup[kSecReturnData as String]=true
    lookup[kSecMatchLimit as String]=kSecMatchLimitOne
    var result: CFTypeRef?
    status=SecItemCopyMatching(lookup as CFDictionary, &result)
    if status == errSecItemNotFound { emit(["key": ""]); exit(0) }
    if status == errSecSuccess, let data=result as? Data,
       let secret=String(data:data,encoding:.utf8) { emit(["key":secret]); exit(0) }
case "set":
    guard let secret=request["key"], !secret.isEmpty else { emit(["error":"empty_key"]); exit(1) }
    let value=[kSecValueData as String: Data(secret.utf8)]
    status=SecItemUpdate(query as CFDictionary,value as CFDictionary)
    if status == errSecItemNotFound {
        var item=query
        item[kSecValueData as String]=Data(secret.utf8)
        item[kSecAttrLabel as String]="Chatbox · 模型 API Key"
        status=SecItemAdd(item as CFDictionary,nil)
    }
case "delete":
    status=SecItemDelete(query as CFDictionary)
    if status == errSecItemNotFound { status=errSecSuccess }
default: break
}
if status == errSecSuccess { emit(["ok":true]) }
else { emit(["error":"keychain_unavailable","status":Int(status)]); exit(1) }
