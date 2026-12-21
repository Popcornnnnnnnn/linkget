import Foundation

if let captureConfig = ScreenCaptureConfig.parse(arguments: CommandLine.arguments) {
    MainActor.assumeIsolated {
        ScreenCaptureRunner.run(config: captureConfig)
    }
} else {
    MainActor.assumeIsolated {
        LinkGetMenuBarLauncher.run()
    }
}
