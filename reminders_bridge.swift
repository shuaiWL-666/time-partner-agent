import Foundation
import EventKit

enum BridgeError: Error { case message(String) }

@main
struct ReminderBridge {
    static let title = "Chatbox · LMI计划"
    static func emit(_ value: [String: Any]) {
        if let data = try? JSONSerialization.data(withJSONObject: value, options: [.sortedKeys]),
           let text = String(data: data, encoding: .utf8) { print(text) }
    }
    static func parseDate(_ value: String) throws -> Date {
        let formatter = ISO8601DateFormatter()
        if let date = formatter.date(from: value) { return date }
        formatter.formatOptions = [.withInternetDateTime, .withFractionalSeconds]
        if let date = formatter.date(from: value) { return date }
        throw BridgeError.message("日期格式无效")
    }
    @MainActor
    static func main() async {
        do {
            let data = FileHandle.standardInput.readDataToEndOfFile()
            let input = try JSONSerialization.jsonObject(with: data) as? [String: Any] ?? [:]
            let action = input["action"] as? String ?? "status"
            let status = EKEventStore.authorizationStatus(for: .reminder)
            let authorized = status == .fullAccess
            if action == "status" { emit(["authorized": authorized, "permission": status.rawValue]); return }
            let store = EKEventStore()
            if action == "request" {
                let granted = try await store.requestFullAccessToReminders()
                emit(["authorized": granted]); return
            }
            guard authorized else { throw BridgeError.message("尚未获得 macOS 提醒事项访问权限，请先点击授权。") }
            let sources = store.sources.filter { $0.sourceType == .calDAV }
            if action == "sources" {
                emit(["sources": sources.map { ["id": $0.sourceIdentifier, "title": $0.title] }]); return
            }
            guard let sourceID = input["source_id"] as? String,
                  let source = sources.first(where: { $0.sourceIdentifier == sourceID }) else {
                throw BridgeError.message("请选择已启用 iCloud 同步的提醒事项账户。")
            }
            var calendar = store.calendars(for: .reminder).first { $0.title == title && $0.source.sourceIdentifier == sourceID }
            if (action == "sync" || action == "test") && calendar == nil {
                let created = EKCalendar(for: .reminder, eventStore: store)
                created.title = title; created.source = source
                try store.saveCalendar(created, commit: true); calendar = created
            }
            guard let calendar = calendar else { emit(["items": []]); return }
            if action == "test" {
                let reminder = EKReminder(eventStore: store)
                let due = Date().addingTimeInterval(120)
                reminder.calendar = calendar
                reminder.title = "Chatbox 通知测试（不是学习任务）"
                reminder.notes = "用于验证关闭 Chatbox 后 iPhone 能否收到提醒；不会计入学习记录。"
                reminder.url = URL(string: "chatbox-lmi://notification-test/" + UUID().uuidString)
                var cal = Calendar(identifier: .gregorian); cal.timeZone = TimeZone(identifier: "Asia/Shanghai")!
                var components = cal.dateComponents([.year,.month,.day,.hour,.minute,.second], from: due)
                components.timeZone = cal.timeZone
                reminder.dueDateComponents = components
                reminder.alarms = [EKAlarm(absoluteDate: due)]
                try store.save(reminder, commit: true)
                emit(["id": reminder.calendarItemIdentifier,"due": ISO8601DateFormatter().string(from: due),"status": "written_not_delivery_verified"])
                return
            }
            let predicate = store.predicateForReminders(in: [calendar])
            let reminders: [EKReminder] = await withCheckedContinuation { continuation in
                store.fetchReminders(matching: predicate) { continuation.resume(returning: $0 ?? []) }
            }
            var managed: [String: EKReminder] = [:]
            for reminder in reminders {
                if let url = reminder.url, url.scheme == "chatbox-lmi", url.host == "block" {
                    managed[String(url.path.dropFirst())] = reminder
                }
            }
            if action == "sync" {
                let obsolete = input["obsolete"] as? [String] ?? []
                for id in obsolete {
                    if let reminder = managed[id] {
                        reminder.alarms = []; reminder.isCompleted = true
                        reminder.notes = (reminder.notes ?? "") + "\nChatbox：原计划已调整，此提醒已停用。"
                        try store.save(reminder, commit: false)
                    }
                }
                for block in input["blocks"] as? [[String: Any]] ?? [] {
                    guard let id = block["id"] as? String, let text = block["title"] as? String,
                          let at = block["start_at"] as? String else { throw BridgeError.message("计划字段缺失") }
                    let reminder = managed[id] ?? EKReminder(eventStore: store)
                    let date = try parseDate(at)
                    reminder.calendar = calendar; reminder.title = text
                    reminder.url = URL(string: "chatbox-lmi://block/" + id)
                    reminder.notes = block["outcome"] as? String ?? ""
                    var cal = Calendar(identifier: .gregorian); cal.timeZone = TimeZone(identifier: "Asia/Shanghai")!
                    var components = cal.dateComponents([.year,.month,.day,.hour,.minute], from: date)
                    components.timeZone = cal.timeZone
                    reminder.dueDateComponents = components
                    if block["completed"] as? Bool == true { reminder.isCompleted = true }
                    if !reminder.isCompleted && date > Date() {
                        let lead = input["lead_minutes"] as? Double ?? 0
                        reminder.alarms = [EKAlarm(absoluteDate: max(date.addingTimeInterval(-lead * 60),Date().addingTimeInterval(1)))]
                    } else { reminder.alarms = [] }
                    try store.save(reminder, commit: false); managed[id] = reminder
                }
                try store.commit()
            } else if action != "fetch" { throw BridgeError.message("不支持的动作") }
            emit(["items": managed.map { id, reminder in
                ["block_id": id, "remote_id": reminder.calendarItemIdentifier,
                 "completed": reminder.isCompleted,
                 "completed_at": reminder.completionDate.map { ISO8601DateFormatter().string(from: $0) } as Any? ?? NSNull()] as [String: Any]
            }])
        } catch BridgeError.message(let message) { emit(["error": message]) }
        catch { emit(["error": error.localizedDescription]) }
    }
}
