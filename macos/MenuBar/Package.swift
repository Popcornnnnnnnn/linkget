// swift-tools-version: 5.9
import PackageDescription

let package = Package(
    name: "LinkGetMenuBar",
    platforms: [
        .macOS(.v13),
    ],
    products: [
        .library(
            name: "LinkGetMenuBarCore",
            targets: ["LinkGetMenuBarCore"]
        ),
        .executable(
            name: "LinkGetMenuBar",
            targets: ["LinkGetMenuBar"]
        ),
    ],
    targets: [
        .binaryTarget(
            name: "Sparkle",
            url: "https://github.com/sparkle-project/Sparkle/releases/download/2.11.1/Sparkle-for-Swift-Package-Manager.zip",
            checksum: "a2117a9371eae8058cee212525e16c0613b553ab068e66e70642e3b0a3ef9628"
        ),
        .target(
            name: "LinkGetMenuBarCore",
            path: "Sources/LinkGetMenuBarCore"
        ),
        .executableTarget(
            name: "LinkGetMenuBar",
            dependencies: ["LinkGetMenuBarCore", "Sparkle"],
            path: "Sources/LinkGetMenuBar",
            linkerSettings: [
                .linkedFramework("AppKit"),
                .linkedFramework("Carbon"),
                .linkedFramework("CoreImage"),
                .linkedFramework("ServiceManagement"),
                .linkedFramework("SwiftUI"),
                .linkedFramework("UniformTypeIdentifiers"),
                .linkedFramework("UserNotifications"),
            ]
        ),
        .testTarget(
            name: "LinkGetMenuBarTests",
            dependencies: ["LinkGetMenuBarCore", "LinkGetMenuBar"],
            path: "Tests/LinkGetMenuBarTests"
        ),
    ]
)
