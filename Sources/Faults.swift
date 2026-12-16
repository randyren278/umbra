import Foundation

/// Conditions a test forces that a machine gives only now and then, so a test fails on its bug every run:
/// UMBRA_FAULTS=name[=value],... under UMBRA_CHECK=1. Each fault is read where its condition arises; with
/// none named, nothing changes. tests/corpus/bugs.json says which bug each one exposes.
let faults: [String: String] = {
    guard environment["UMBRA_CHECK"] == "1", let spec = environment["UMBRA_FAULTS"], !spec.isEmpty else { return [:] }
    var named: [String: String] = [:]
    for item in spec.split(separator: ",") {
        let parts = item.split(separator: "=", maxSplits: 1).map(String.init)
        named[parts[0]] = parts.count > 1 ? parts[1] : ""
    }
    return named
}()

/// Whether a test turned this fault on.
func fault(_ name: String) -> Bool { faults[name] != nil }

/// A fault's number (UMBRA_FAULTS=name=0.5); 0 when it is off.
func faultSeconds(_ name: String) -> Double {
    guard let value = faults[name] else { return 0 }
    guard let seconds = Double(value), seconds >= 0 else { fail(64, "umbra: UMBRA_FAULTS \(name)=\(value) is not a number of seconds") }
    return seconds
}
