// swift-tools-version:5.9
import PackageDescription

let package = Package(
    name: "WiFiAuditorKit",
    // CommonCrypto (PBKDF2/HMAC) solo está disponible en plataformas Apple.
    platforms: [.iOS(.v16), .macOS(.v13)],
    products: [
        .library(name: "WiFiAuditorKit", targets: ["WiFiAuditorKit"]),
    ],
    targets: [
        .target(name: "WiFiAuditorKit"),
        .testTarget(
            name: "WiFiAuditorKitTests",
            dependencies: ["WiFiAuditorKit"]
        ),
    ]
)
