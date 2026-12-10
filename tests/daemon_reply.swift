import Foundation

@main
struct DaemonReplyTest {
    static func main() {
        let execution = Date(timeIntervalSinceReferenceDate: 1000)
        let deadline = DaemonReplyDeadline(execution)
        let success = Data("{\"ok\":true,\"result\":{\"value\":7}}\n".utf8)
        let failure = Data("{\"ok\":false,\"error\":{\"code\":2,\"message\":\"fixture deadline settled\"}}\n".utf8)
        let malformed = Data("not JSON\n".utf8)
        let duringGrace = execution.addingTimeInterval(0.05)
        let afterGrace = execution.addingTimeInterval(0.101)

        precondition(deadline.delivery == execution.addingTimeInterval(0.1))
        precondition(DaemonReplyDeadline(.distantFuture).delivery == .distantFuture)
        guard case .success(let value) = deadline.decode(success, receivedAt: execution),
              value["value"] as? Int == 7 else { fatalError("success at the execution deadline was lost") }
        guard case .elapsed = deadline.decode(success, receivedAt: duringGrace) else {
            fatalError("success arrived after the execution deadline")
        }
        for instant in [duringGrace, deadline.delivery] {
            guard case .failure(let error) = deadline.decode(failure, receivedAt: instant),
                  error["code"] as? Int == 2, error["message"] as? String == "fixture deadline settled" else {
                fatalError("the client lost an authoritative failure within the delivery grace")
            }
        }
        guard case .elapsed = deadline.decode(failure, receivedAt: afterGrace) else {
            fatalError("a failure arrived after the delivery grace")
        }
        guard case .unreadable = deadline.decode(malformed, receivedAt: duringGrace) else {
            fatalError("a malformed reply was not rejected")
        }
    }
}
