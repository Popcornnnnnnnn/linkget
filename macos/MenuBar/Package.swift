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
        .target(
            name: "LinkGetMenuBarCore",
            path: "Sources/LinkGetMenuBarCore"
        ),
        .executableTarget(
            name: "LinkGetMenuBar",
            dependencies: ["LinkGetMenuBarCore"],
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
