import XCTest
@testable import WiFiAuditorKit

final class EstimatorTests: XCTestCase {

    func testKeyspace() {
        XCTAssertEqual(Estimator.keyspaceSize(charsetSize: 10, length: 4), 10_000)
        XCTAssertEqual(Estimator.keyspaceSize(charsetSize: 0, length: 8), 0)
    }

    func testAverageIsHalfWorst() {
        let est = Estimator.bruteforce(charsetSize: 10, length: 8, guessesPerSecond: 1000)
        XCTAssertEqual(est.keyspace, 1e8, accuracy: 1)
        XCTAssertEqual(est.averageSeconds, est.worstCaseSeconds / 2, accuracy: 1e-6)
    }

    func testLongerTakesLonger() {
        let short = Estimator.bruteforce(charsetSize: 62, length: 8, guessesPerSecond: 1e6)
        let long = Estimator.bruteforce(charsetSize: 62, length: 12, guessesPerSecond: 1e6)
        XCTAssertGreaterThan(long.worstCaseSeconds, short.worstCaseSeconds)
    }

    func testCharsetDetection() {
        XCTAssertEqual(Estimator.charsetSize(of: "12345678"), 10)
        XCTAssertEqual(Estimator.charsetSize(of: "abcdEFGH"), 52)
        XCTAssertEqual(Estimator.charsetSize(of: "Abc123!@"), 26 + 26 + 10 + 33)
    }

    func testHumanize() {
        XCTAssertEqual(Estimator.humanize(0.5), "500 ms")
        XCTAssertTrue(Estimator.humanize(3).contains("segundo"))
        XCTAssertTrue(Estimator.humanize(400 * 24 * 3600).contains("año"))
        XCTAssertEqual(Estimator.humanize(.infinity), "prácticamente infinito")
    }
}
