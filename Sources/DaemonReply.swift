import Foundation

/// Reply delivery has a short grace for deadline failures, without extending the command's execution.
struct DaemonReplyDeadline {
    enum Outcome {
        case elapsed
        case unreadable
        case success([String: Any])
        case failure([String: Any])
    }

    let execution: Date
    let delivery: Date

    init(_ execution: Date) {
        self.execution = execution
        delivery = execution == .distantFuture ? execution : execution.addingTimeInterval(0.1)
    }

    func decode(_ data: Data, receivedAt: Date) -> Outcome {
        guard receivedAt <= delivery else { return .elapsed }
        guard let reply = try? JSONSerialization.jsonObject(with: data) as? [String: Any] else {
            return .unreadable
        }
        if reply["ok"] as? Bool == true {
            guard receivedAt <= execution else { return .elapsed }
            return .success(reply["result"] as? [String: Any] ?? [:])
        }
        return .failure(reply["error"] as? [String: Any] ?? [:])
    }
}
