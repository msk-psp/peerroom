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
        if CommandLine.arguments.last == "unsafe" {
            do {
                _ = try model.archive.list()
                fatalError("Opened an unrelated or shared database")
            } catch {}
            print("unsafe history rejected")
            return
        }
        if CommandLine.arguments.count == 3 {
            try reopen(model)
            return
        }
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
        precondition(!model.saveFailed)

        model.reset(clear: false)
        try await wait { model.loading }
        model.select = false
        model.ask()
        try await wait { model.running }
        precondition(model.result?.results?.count == 3 && model.posts.count == 3)
        precondition(model.title == "토론 완료")
        precondition(!model.saveFailed)

        model.reset(clear: false)
        try await wait { model.loading }
        model.select = true
        model.topic = "결선"
        model.ask()
        try await wait { model.running }
        precondition(model.result?.rounds?.count == 2 && model.title == "과반 미달")

        model.reset(clear: false)
        try await wait { model.loading }
        model.select = true
        model.topic = "stop"
        model.ask()
        try await wait { model.phase != "review" && model.running }
        precondition(model.status("p1") == "다른 답변 평가 중")
        let partial = try model.archive.read(model.recordID!)
        precondition(!partial.complete && partial.output?.drafts?.count == 3)
        do {
            try model.delete(partial.id)
            fatalError("Active record was deleted")
        } catch {}
        model.stop()
        try await wait { model.running }
        precondition(model.error != nil && model.result == nil)
        precondition(!model.saveFailed)
        print("question checks passed")
    }

    // A different process with neither the Python engine nor the profile book.
    @MainActor static func reopen(_ model: QuestionSession) throws {
        let db = model.archive
        let rows = try db.list()
        precondition(rows.count == 4)
        let matches = try db.list(search: "가상 질문")
        let participants = try db.list(search: "ONE", limit: 2)
        let literal = try db.list(search: "%' OR 1=1")
        precondition(matches.count == 2 && participants.count == 2 && literal.isEmpty)
        let stopped = try db.read(rows[0].id)
        precondition(stopped.error != nil && !stopped.complete && stopped.output?.drafts?.count == 3)
        let tied = try db.read(rows[1].id)
        precondition(tied.status == "과반 미달" && tied.output?.rounds?.count == 2)
        precondition(tied.output?.runoff?.count == 3 && tied.output?.winner == nil)
        let free = try db.read(rows[2].id)
        precondition(free.complete && !free.select && free.posts.count == 3 && free.output?.results?.count == 3)
        precondition(free.members == ["One", "Three", "Two"] && free.name("p1") == "One")
        precondition(Set(free.posts.compactMap(\.text)) == Set(["p1", "p2", "p3"]))
        let chosen = try db.read(rows[3].id)
        precondition(chosen.complete && chosen.select && chosen.output?.winner == "A")
        precondition(chosen.output?.rounds?.first?.reasons.first?.text == "clear")
        precondition(chosen.output?.feedback?["A"] == ["check", "check"])
        precondition(chosen.output?.answers?.count == 3 && chosen.output?.debate?.count == 3)
        precondition(chosen.output?.drafts?.count == 3 && chosen.output?.rounds?.first?.counts["A"] == 2)
        try model.delete(free.id)
        let remaining = try db.list()
        precondition(remaining.count == 3 && !remaining.contains { $0.id == free.id })
        precondition(!model.running && !model.loading && model.profiles.isEmpty)
        print("history checks passed")
    }
}
