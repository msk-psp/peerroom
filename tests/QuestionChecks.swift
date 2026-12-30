// Drive the macOS view model and its real JSON pipe against an isolated test home.
import Foundation

@main struct QuestionChecks {
    @MainActor static func wait(_ pending: () -> Bool) async throws {
        for _ in 0..<600 {
            if !pending() { return }
            try await Task.sleep(nanoseconds: 50_000_000)
        }
        fatalError("Question timed out")
    }

    @MainActor static func main() async throws {
        let home = URL(fileURLWithPath: CommandLine.arguments[1])
        let model = QuestionSession(home: home, engine: home.appendingPathComponent("questions.pyz"))
        model.load()
        try await wait { model.loading }
        precondition(model.profiles.count == 3)
        model.topic = "가상 질문"
        model.picked = Array(model.profiles.prefix(2))
        precondition(model.valid)
        model.select = true
        precondition(!model.valid)
        model.picked = model.profiles
        model.ask()
        try await wait { model.running }
        precondition(model.result?.winner == "A" && model.result?.rounds?.first?.counts["A"] == 2)
        precondition(model.title == "선정 완료" && model.status("p1") == "완료")

        model.reset(clear: false)
        try await wait { model.loading }
        model.select = false
        model.ask()
        try await wait { model.running }
        precondition(model.result?.results?.count == 3 && model.posts.count == 3)
        precondition(model.title == "토론 완료")

        model.reset(clear: false)
        try await wait { model.loading }
        model.select = true
        model.topic = "stop"
        model.ask()
        try await wait { model.phase != "draft" && model.running }
        precondition(model.status("p1") == "독립 답변 생성 중")
        model.stop()
        try await wait { model.running }
        precondition(model.error != nil && model.result == nil)
        print("question checks passed")
    }
}
