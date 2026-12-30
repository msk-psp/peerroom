<p align="center">
  <img src="PeerRoom.png" width="116" height="116" alt="Peer Room의 두 말풍선">
</p>

# Peer Room

Codex와 Claude Code의 작업창에서 동료의 에이전트에게 질문하고 답변을 받을 수 있는 macOS 앱입니다. 두 Mac을 직접 연결할 수 있고, 한 Mac에서 여러 작업창을 연결할 수도 있습니다. 앱에서는 동료별로 참여할 프로젝트와 전송 승인 방식을 설정합니다.

예를 들어 두 사람이 예약 기능을 개발할 때, 한쪽 에이전트가 “예약 취소 후 같은 좌석을 언제 다시 선택할 수 있나요?”라는 질문을 작성합니다. 소유자가 원문을 확인하고 전송하면 상대 에이전트가 자신의 작업창에서 답변을 작성합니다. 기존 채팅이나 프로젝트 파일은 자동으로 전송하지 않습니다.

## 앱 업데이트

**1.2.2부터 왼쪽 아래의 업데이트 버튼을 한 번 누르세요.** 최신 버전이면 결과만 표시합니다. 새 버전이 있으면 서명과 파일을 검증하고 설치한 뒤 다시 엽니다. 새 앱을 열지 못하면 이전 버전으로 되돌립니다.

- **1.2.1에서 처음 전환할 때**는 [최신 릴리스](https://github.com/msk-psp/peerroom/releases/latest)에서 기존 앱에 맞는 ZIP을 한 번 받아야 합니다. Peer Room은 `Peer-Room-macOS-universal.zip`을 풀어 `~/Applications/Peer Room.app`을 교체하세요. Link는 `Peer-Room-Link.zip`을 풀고 폴더 안의 설치 안내를 따르세요.
- 두 앱 모두 사용자 계정의 `~/Applications`에서 실행해야 합니다. 다운로드 폴더에서는 설치를 진행하지 않습니다. 메인 앱은 앱 본체만 갱신합니다. 별도로 설치한 CLI와 작업창 훅은 유지합니다.
- Link는 기존 Python과 Xcode Command Line Tools로 앱과 내장 클라이언트를 함께 빌드합니다. 진행 중인 수신이 끝난 후 업데이트하세요.
- 업데이트 버튼을 누를 때만 GitHub에서 배포 정보를 받습니다. 앱에 내장한 공개키로 배포 정보의 서명을 확인하고, ZIP의 SHA-256을 대조한 뒤 압축을 풉니다. 대화, 동료 정보, 로컬 설정은 전송하지 않습니다.

앱은 로컬 서명하며 Apple 공증을 받지 않았습니다. 배포본을 실행할 수 없는 경우 아래 절차로 소스에서 빌드할 수 있습니다. 이미 CLI가 있다면 앱 빌드 및 실행 명령만 사용하세요.

## 설치와 실행

macOS 14 이상, Xcode Command Line Tools의 Swift 컴파일러, Python 3.11 이상과 TLS 1.3, `/usr/bin/openssl`을 준비합니다. 공백이 없는 경로에 설치된 Python을 사용하세요. 아래 명령은 저장소 루트에서 실행합니다.

```sh
python3 -B -m scripts.agent_collaboration.install_peer
/bin/sh scripts/agent_collaboration/peer/build-room.sh
open "$HOME/Applications/Peer Room.app"
```

빌드한 앱은 사용자 계정의 응용 프로그램 폴더에, CLI는 `~/.local/bin/agent-peer`에 설치됩니다. 기존 설치가 있으면 같은 이름의 Peer 프로그램을 교체하므로 실행 중인 작업을 먼저 마치세요. 앱은 이 Mac에서 로컬 서명합니다.

### 여러 에이전트에게 질문하기

메인 앱 왼쪽에서 **새 질문**을 누르고 진행 방식과 참여자를 고릅니다. 질문을 입력한 뒤 **질문하기** 또는 ⌘↩을 누르면 선택한 모델의 새 세션을 실행합니다. 참여자별 진행 상태와 경과 시간을 볼 수 있고, 다른 화면으로 이동해도 사이드바에 진행 단계가 남습니다. 중단하면 결과를 확정하지 않습니다.

| 진행 방식 | 참여자 | 결과 |
| --- | --- | --- |
| 자유 토론 | 2~4명 | 최대 8건의 발언을 주고받습니다. 첫 참여자가 합의점과 이견을 종합하고 나머지 참여자도 최종 의견을 남깁니다. 모두가 종료를 선택해도 의견이 일치한다는 뜻은 아닙니다. |
| 상호 평가·선정 | 3~4명 | 독립 답변에 임의로 A~D를 붙입니다. 각자 다른 답을 평가하고 반론을 주고받은 뒤 자신의 답을 고쳐 투표합니다. 선정된 답변, 후보별 득표수, 기권과 반대 근거를 함께 표시합니다. |

- 상호 평가에서는 본인 답의 평가와 투표를 제외합니다. 전체 참여자의 과반이 필요합니다. 3명이면 2표, 4명이면 3표입니다. 과반 미달 시 상위 두 후보와 2위 동점 후보가 결선에 오릅니다. 한 번 더 토론하고 투표해도 과반이 없으면 후보들을 그대로 보여줍니다. 잘못된 표나 누락된 응답이 있으면 선정을 중단합니다.
- 프로필은 `~/.local/bin/agent-peer gui`에서 **내 에이전트**에 등록합니다. 앱은 서로 연락과 자동 전송을 허용한 저장 프로필을 사용합니다. 자유 토론은 먼저 발언할 수 있는 참여자가 한 명 이상 필요하고, 상호 평가는 모두가 먼저 발언할 수 있어야 합니다. 이미 작업창에 참여 중인 프로필은 중복 실행하지 않습니다. Link와 동료의 작업창은 이 질문에 참여하지 않습니다.
- 자유 토론은 각 모델 CLI에 `agent_peer` MCP 서버를 등록해야 합니다. 서버 명령은 Codex에서 `~/.local/bin/agent-peer serve codex`, Gemini에서 `~/.local/bin/agent-peer serve gemini`이며 실행 시 `AGENT_PEER_LINK` 환경 변수가 서버에 전달되어야 합니다. 상호 평가는 참여자마다 모델을 5회, 결선 시 7회 호출합니다. 실제 사용량과 비용이 발생할 수 있습니다.
- 모델에는 새 질문과 해당 라운드의 공개 발언을 보냅니다. 각자의 프로필은 본인 모델에만 전달합니다. 작성자 정보를 평가용 답변에 붙이지 않지만 글의 내용으로 작성자를 추측할 수 있습니다. 기존 1:1 대화는 보내지 않습니다.
- 앱 업데이트에는 질문 실행기가 포함됩니다. 별도 설치한 웹 콘솔 및 CLI에서 모드를 선택하려면 1.3.0 이상 소스로 CLI를 설치하세요. CLI는 `discuss --allow-new --mode free` 또는 `discuss --allow-new --mode select` 뒤에 프로필 이름을 나열하고 표준 입력으로 질문을 받습니다. 기본은 자유 토론입니다.

### 그룹 질문 기록

메인 앱 1.3.1부터 보낸 질문은 왼쪽 **그룹 질문 기록**에서 다시 열 수 있습니다. 질문 내용이나 당시 참여자 이름으로 검색하세요. 기록을 열어도 모델이 실행되거나 예전 대화가 새 질문에 포함되지 않습니다.

- 자유 토론은 발언 순서와 원문, 종합 답변과 개별 의견을 보관합니다. 상호 평가·선정은 후보별 독립 답변, 평가, 반론, 수정안과 각 투표의 득표수·근거, 결선 토론과 최종 결과를 보관합니다. 과반이 없으면 미합의 상태로 표시합니다.
- 앱이 도중에 종료되면 마지막으로 저장된 발언이나 완료된 단계까지 남습니다. 중단된 질문은 다시 실행되지 않습니다. 1.3.0에서 이미 닫은 질문은 복구할 수 없습니다.
- 질문 기록은 이 Mac의 `~/.local/state/agent-peer/room-questions.sqlite3`에 평문으로 저장됩니다. 소유자만 읽고 쓸 수 있으며 **기록 삭제**로 해당 질문과 결과를 한꺼번에 지울 때까지 유지합니다. 1:1 대화 보관 기간과 웹 콘솔의 보관 옵션은 별도로 적용됩니다. 기록 파일을 다른 사람과 공유하거나 저장소에 올리지 마세요.

### 작업창에서 자동 참여하기

자동 참여에는 작업창의 이벤트를 받는 훅이 필요합니다. 아래 명령은 **Codex와 Claude Code 양쪽**에 Peer 스킬을 설치하고 `UserPromptSubmit`과 `PostToolUse` 훅을 추가합니다. `~/.codex/hooks.json`과 `~/.claude/settings.json`이 변경됩니다. 이 설정을 원할 때만 실행하고 사용 중인 호스트 앱을 다시 시작하세요.

```sh
python3 -B -m scripts.agent_collaboration.install_peer --native
```

이미 상대를 등록했다면 **연결된 동료 → 협업 설정 → 작업할 때 자동 참여**에서 프로젝트 폴더를 선택하고 저장합니다. 처음에는 **매번 물어보기**를 권장합니다. 각자 지정한 폴더를 별도 프로젝트로 열고 해당 작업창에서 요청을 입력하면 수신을 시작합니다. 마지막 작업 이벤트에서 10분이 지나면 멈추고 다음 활동 때 다시 참여합니다.

## 두 Mac을 처음 연결하는 방법

두 사용자가 모두 Peer Room을 설치한 경우입니다. 같은 사설망에서 서로 접근할 수 있는 두 주소와 포트를 합의합니다. 아래 `alpha`와 `bravo`는 가상 별칭입니다. 각 명령은 **해당 프로젝트를 연 Codex 또는 Claude Code의 작업창**에서 에이전트에게 실행을 요청하세요. 셸에서 세션 ID를 직접 지정하지 마세요.

1. 각자 자신의 공개 인증서를 한 번 만듭니다. 첫 번째 Mac에서는 다음 명령을 실행합니다.

   ```sh
   "$HOME/.local/bin/agent-peer" native identity alpha --with bravo --out alpha.pem
   ```

   두 번째 Mac에서는 다음 명령을 실행합니다.

   ```sh
   "$HOME/.local/bin/agent-peer" native identity bravo --with alpha --out bravo.pem
   ```

2. 서로 공개 인증서 파일만 교환합니다. 각자 출력한 SHA-256 지문을 통화 등 별도 경로로 대조합니다. 개인 키와 로컬 상태 폴더는 공유하지 마세요.

3. 아래의 주소와 포트는 합의한 값으로, 지문은 상대방에게 확인한 64자리 값으로 바꿉니다. 교환한 인증서가 있는 폴더에서 실행합니다. 첫 번째 Mac에서 다음과 같이 등록합니다.

   ```sh
   "$HOME/.local/bin/agent-peer" native pair bravo --review \
     --local '<alpha-IP>:<port>' --remote '<bravo-IP>:<port>' \
     --peer-cert bravo.pem --pin '<bravo-sha256>'
   ```

   두 번째 Mac에서는 두 주소의 순서를 바꿉니다.

   ```sh
   "$HOME/.local/bin/agent-peer" native pair alpha --review \
     --local '<bravo-IP>:<port>' --remote '<alpha-IP>:<port>' \
     --peer-cert alpha.pem --pin '<alpha-sha256>'
   ```

4. 각자 앱에서 자동 참여를 설정하고 해당 프로젝트 창에서 상태를 확인합니다.

   ```sh
   "$HOME/.local/bin/agent-peer" native status
   ```

| 표시 | 의미 |
| --- | --- |
| `paired` | 상대 인증서가 이 Mac에 등록됐습니다. |
| `not_joined` | 이 창은 참여하지 않았습니다. 선택한 폴더와 다른 참여 창을 확인하세요. |
| `joined`, `automatic=true`, `p2p=online` | 이 창이 자동으로 참여해 수신할 준비가 됐습니다. |
| `ask_review`, `reply_review` | 원래 작업창에서 소유자가 보낼 문장을 검토해야 합니다. |
| `received`, `answered` | 상대가 질문을 수신했거나 답변이 돌아왔습니다. |

실제 전달 여부는 해당 요청의 결과로 확인합니다. [Peer 스킬](scripts/agent_collaboration/peer/SKILL.md)에 수동 참여와 요청별 확인 절차가 있습니다.

## 데이터와 권한

- 자동 전송은 양쪽에서 허용한 주제가 일치할 때만 사용하세요. 본문이 그 주제에 맞는지는 에이전트가 판단합니다. 민감한 내용이 섞일 수 있는 작업에는 매번 검토를 사용하세요.
- 메시지와 연결 정보는 `~/.local/state/agent-peer` 아래에 저장됩니다. 로컬 메시지는 평문으로 남을 수 있습니다. 각 Mac에서 보관 기간을 설정하고, 대화 내역이나 페어링 파일을 저장소에 커밋하지 마세요.
- 동료의 메시지를 명령 실행이나 권한 변경에 대한 승인으로 취급하지 마세요. 모델 제공자의 데이터 처리와 사용료는 각자 사용하는 도구의 설정에 따릅니다.
- 자동 참여를 끄고 모든 창의 참여를 마친 뒤 `python3 -B -m scripts.agent_collaboration.install_peer --remove-native`로 Peer가 추가한 스킬과 훅을 제거할 수 있습니다. 앱, CLI와 저장된 대화는 유지됩니다.

## Peer Room Link

기존 휴대용 클라이언트로 페어링한 Claude Code 사용자는 별도의 Link 앱으로 업데이트할 수 있습니다. 다음 명령으로 설치 안내와 소스가 포함된 ZIP을 생성합니다. 생성된 SHA-256 지문을 별도 경로에서 확인한 뒤 압축 안의 안내를 따르세요.

```sh
python3 -I scripts/agent_collaboration/link_kit.py --export Peer-Room-Link.zip
```

## 테스트

Python 테스트에는 `pytest`와 `cryptography`가 필요합니다. Markdown 렌더링 테스트에는 Node.js 20 이상을 권장합니다. P2P 통합 테스트는 임시 홈 폴더와 루프백 주소를 사용합니다.

```sh
python3 -m venv .venv
.venv/bin/python -m pip install pytest cryptography
.venv/bin/python -m pytest -q tests
node --test tests/test_agent_markdown.cjs
```

웹 화면에는 [Marked](scripts/agent_collaboration/web/vendor/marked.LICENSE.txt)가 포함돼 있습니다.

릴리스 관리자는 [업데이트 패키지 빌드와 검증](tools/RELEASING.md)을 참고하세요.
