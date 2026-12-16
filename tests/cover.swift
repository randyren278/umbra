// An opaque window over every screen, above other apps' windows, for N seconds: cover.swift SECONDS
import AppKit
let app = NSApplication.shared
app.setActivationPolicy(.accessory)
let frame = NSScreen.screens.reduce(NSRect.zero) { $0.union($1.frame) }
let w = NSWindow(contentRect: frame, styleMask: .borderless, backing: .buffered, defer: false)
w.level = .screenSaver
w.isOpaque = true
w.backgroundColor = .black
w.orderFrontRegardless()
print("covered \(frame)"); fflush(stdout)
DispatchQueue.main.asyncAfter(deadline: .now() + Double(CommandLine.arguments[1])!) { exit(0) }
app.run()
