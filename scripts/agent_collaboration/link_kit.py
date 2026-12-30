"""Export or install a standalone Peer Room Link for an existing Claude Code pairing."""

import argparse
import hashlib
import json
import os
import platform
import plistlib
import re
import ssl
import stat
import subprocess
import sys
import tempfile
import zipfile
from pathlib import Path

NAME = "Peer Room Link"
BUNDLE = "local.agent-peer.room.link"
SOURCE = Path(__file__).resolve().parent
ROOT = Path.home() / ".local/state/agent-peer-p2p"
APPS = Path.home() / "Applications"
APP = APPS / (NAME + ".app")
PROGRAM = "Applications/Peer Room Link.app/Contents/Resources/peer-link.pyz"
SWIFT = ("PeerRoom.swift", "Conversations.swift", "Alerts.swift", "Sharing.swift", "Updates.swift", "Questions.swift", "QuestionHistory.swift")
CLIENT = ("direct", "native", "p2p", "pairing", "personas", "journal", "participation")
PYTHON = ("__main__.py", "peer/__init__.py") + tuple(
    "peer/" + name + ".py" for name in CLIENT
)
HOOK = (
    'if { [ -s "$HOME/.local/state/agent-peer-p2p/native.json" ] || '
    '[ -s "$HOME/.local/state/agent-peer-p2p/room-auto" ]; } && '
    f'[ -x "$HOME/{PROGRAM}" ]; then "$HOME/{PROGRAM}" notice claude; fi'
)

README = """# Peer Room Link v{version} 설치 및 업데이트

기존 휴대용 Peer를 사용한 Mac 계정에서 설치합니다. 인증서, 키, 페어링을 옮길 필요가 없습니다.
소스에서 직접 빌드하고 로컬 서명합니다. macOS 14 이상, Python 3.10 이상과 TLS 1.3,
Xcode Command Line Tools의 Swift 컴파일러가 필요합니다. 관리자 권한은 사용하지 않습니다.

1.2.2 이상을 이미 설치했다면 왼쪽 아래의 업데이트 버튼을 누르세요. 수신 중인 작업이 끝난 뒤
새 버전을 받아 검증하고 이 Mac에서 빌드한 다음 다시 엽니다. 기존 훅과 보관 설정은 유지합니다.
처음 설치하거나 버튼이 없는 버전을 사용 중이면 아래 절차를 따르세요.

1. 전달받은 ZIP의 SHA-256을 별도 경로로 대조합니다. 일치하면 새 폴더에 풀고 소스를 확인합니다.
2. 기존 Peer Room Link 앱을 닫습니다. 진행 중인 질문이 있으면 먼저 처리하세요. 기존 수신이 끝난 상태에서 진행합니다.
3. 압축을 푼 폴더의 Claude Code에서 아래 순서로 실행합니다. 첫 명령은 설치 가능 여부만 확인합니다.

~~~sh
python3 -I install.py
python3 -I install.py --install --claude-hook
~~~

설치는 이 사용자 계정의 기존 Peer Room Link만 갱신합니다. --claude-hook은 Claude Code의 사용자 설정에
UserPromptSubmit과 PostToolUse 명령을 추가합니다. 동의하지 않으면 --claude-hook을 빼고 실행합니다.
기존 설정과 다른 훅은 유지합니다. 자동 참여를 쓰려면 설정 변경에 동의한 뒤 Claude Code를 다시 시작하세요.
기존 휴대용 파일로 수신을 동시에 시작하지 마세요. 앱이 켜져 있지 않아도 훅은 동작합니다.

4. ~/Applications/Peer Room Link.app에서 연결된 동료의 조절 버튼을 누릅니다. 자동 참여를 켜고
본인의 작업 폴더 하나를 선택합니다. 두 쪽의 폴더 이름은 달라도 됩니다. 직접 지정한 폴더에서만 사용하세요.
기본은 매번 물어보기입니다. 물어보지 않기를 선택했다면 합의한 공개 주제를 한 줄에 하나씩 똑같이 입력합니다.
양쪽이 허용한 주제만 자동 전송합니다. 주제의 실제 의미는 에이전트가 판단합니다. 그 밖에는 보낼 원문을 확인합니다.
폴더를 지정해도 파일이나 대화 기록을 자동 전송하지 않습니다. 주소와 포트는 기존 페어링을 사용합니다.

5. 두 사용자 모두 각자 지정한 폴더를 별도 프로젝트로 열고 그 창에서 입력하거나 도구를 쓰면 10분간 수신합니다. 작업 중 갱신되며 다음 활동에 다시 참여합니다.
같은 동료에게 먼저 참여한 한 창만 사용합니다. 상대 PC가 꺼져 있거나 모델이 쉬는 동안 새 모델을 띄우지 않습니다.
문제가 있으면 기존 Claude Code의 해당 폴더에서 다음 명령으로 상태를 확인합니다.

~~~sh
"$HOME/Applications/Peer Room Link.app/Contents/Resources/peer-link.pyz" --version
"$HOME/Applications/Peer Room Link.app/Contents/Resources/peer-link.pyz" status
~~~

첫 명령은 {version}을 표시합니다. 두 번째 명령의 not_joined는 현재 창이 미참여 상태라는 뜻입니다.
폴더와 훅 설치 여부, Claude Code 재시작을 확인합니다. p2p가 online이면 이 Mac은 수신 준비 상태입니다.

새로 전달된 메시지의 기본 보관은 참여 중에만입니다. 모든 대화 아래에서 직접 삭제할 때까지, 24시간 또는
7일을 선택할 수 있습니다. 저장한 문장은 이 Mac 사용자 전용 공간에 평문으로 보관합니다.
직접 삭제할 때까지 보관한 기록은 메시지의 휴지통이나 목록의 보관 기록 삭제로 지웁니다. 상대방의 기록은 별개입니다.

자동 참여를 끄려면 동료 설정에서 끄고 저장하세요. 등록은 유지합니다. 설정 변경은 현재 참여와 남은 요청을 끝냅니다.
훅 제거는 각 대상의 자동 참여를 끄고 수신이 끝난 뒤 여기에서 python3 -I install.py --remove-hook으로 합니다.
방화벽 변경, 자동 로그인 등록, 첫 메시지 전송은 하지 않습니다. 비밀키와 세션 식별자는 공유하지 마세요.
"""


def guard(ok, message):
    if not ok:
        raise SystemExit(message)


def replace(text, old, new):
    guard(text.count(old) == 1, "Source mismatch: " + old)
    return text.replace(old, new)


def package_version(package):
    source = (package / "__init__.py").read_text()
    match = re.search(
        r'^__version__ = "([0-9]+\.[0-9]+\.[0-9]+)"$', source, re.MULTILINE
    )
    guard(match, "Missing Peer release version")
    return match[1]


def sources():
    """Explicit source list only. Never read a pairing, host setting, or OS credential."""
    yield "install.py", Path(__file__).read_text()
    yield "README.md", README.replace("{version}", package_version(SOURCE))
    yield "src/peer/__init__.py", (SOURCE / "__init__.py").read_text()
    yield (
        "src/__main__.py",
        (
            "import argparse, os\nfrom peer import native\nos.umask(0o077)\n"
            "parser = argparse.ArgumentParser(description='Peer Room Link')\n"
            "native.options(parser, portable=True)\n"
            "raise SystemExit(native.main(parser.parse_args(), None))\n"
        ),
    )
    for name in CLIENT:
        text = (SOURCE / (name + ".py")).read_text()
        if name == "direct":
            text = replace(
                text, '/ "state" / "agent-peer"', '/ "state" / "agent-peer-p2p"'
            )
        if name == "journal":
            text = replace(
                text, "Applications/Peer Room.app/", "Applications/Peer Room Link.app/"
            )
            text = replace(
                text, '".local/state/agent-peer"', '".local/state/agent-peer-p2p"'
            )
            text = replace(text, '".local/bin/agent-peer"', '"' + PROGRAM + '"')
        if name == "native":
            text = replace(
                text,
                "Use the peer skill to check agent-peer native inbox and status.",
                "Use the installed CLI at $HOME/"
                + PROGRAM
                + " (quote its path) from the approved folder. Check inbox and status. "
                "Send new text via stdin to ask CONTACT or reply ID with --topic TOPIC. "
                "Check result ID --wait 20. For ask_review or reply_review, show this owner "
                "the exact draft and wait for permission before confirm ID. Do not run online or room.",
            )
        yield "src/peer/" + name + ".py", text
    yield "src/PeerRoom.icns", (SOURCE / "peer/PeerRoom.icns").read_bytes()
    for name in SWIFT:
        text = (SOURCE / "peer" / name).read_text()
        if name in ("PeerRoom.swift", "Conversations.swift"):
            text = replace(
                text, '".local/state/agent-peer"', '".local/state/agent-peer-p2p"'
            )
        if name == "PeerRoom.swift":
            text = replace(
                text,
                'Window("Peer Room", id: "room")',
                'Window("Peer Room Link", id: "room")',
            )
        if name == "Sharing.swift":
            text = replace(text, '".local/bin/agent-peer"', '"' + PROGRAM + '"')
            text = replace(text, '["native", "room"]', '["room"]')
        yield "src/" + name, text


def export(path):
    guard(path.suffix == ".zip", "Choose a new zip path")
    contents = list(sources())
    with zipfile.ZipFile(path, "x", compression=zipfile.ZIP_DEFLATED) as out:
        for file, data in contents:
            out.writestr(path.stem + "/" + file, data)
    print(hashlib.sha256(path.read_bytes()).hexdigest(), path.name)


def ready():
    guard(
        not ROOT.is_symlink() and not APP.is_symlink(),
        "기존 Peer 경로를 확인해 주세요.",
    )
    for dest in (ROOT, APPS, APP):
        if dest.exists():
            s = dest.stat()
            guard(
                dest.is_dir()
                and not dest.is_symlink()
                and s.st_uid == os.getuid()
                and not s.st_mode & (0o077 if dest == ROOT else 0o022),
                "설치 폴더 권한을 확인해 주세요.",
            )
    if APP.exists():
        meta = plistlib.loads((APP / "Contents/Info.plist").read_bytes())
        guard(meta.get("CFBundleIdentifier") == BUNDLE, "다른 앱은 교체할 수 없습니다.")
        subprocess.run(
            ["/usr/bin/codesign", "--verify", "--strict", str(APP)], check=True
        )
    guard(
        not os.path.lexists(ROOT / "native.json"),
        "기존 창에서 참여를 끝내고 다시 설치해 주세요.",
    )


def hook(home, remove=False):
    path = home / ".claude/settings.json"
    guard(
        not path.parent.is_symlink() and not path.is_symlink(),
        "Claude 설정 경로를 확인해 주세요.",
    )
    if path.exists():
        st = path.stat()
        guard(
            stat.S_ISREG(st.st_mode)
            and st.st_uid == os.getuid()
            and st.st_nlink == 1
            and not st.st_mode & 0o022,
            "Claude 설정 파일의 소유권과 권한을 확인해 주세요.",
        )
    original = path.read_bytes() if path.exists() else None
    data = json.loads(original) if original else {}
    hooks = data.setdefault("hooks", {})
    entry = {"hooks": [{"type": "command", "command": HOOK, "timeout": 3}]}
    changed = False
    for event in ("UserPromptSubmit", "PostToolUse"):
        groups = hooks.get(event, [])
        guard(isinstance(groups, list), "Claude 설정의 hooks 형식을 확인해 주세요.")
        if remove and entry in groups:
            groups.remove(entry)
            if not groups:
                hooks.pop(event)
            changed = True
        elif not remove and entry not in groups:
            hooks[event] = [*groups, entry]
            changed = True
    if changed:
        path.parent.mkdir(mode=0o700, exist_ok=True)
        with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as temp:
            try:
                temp.write(
                    (json.dumps(data, ensure_ascii=False, indent=2) + "\n").encode()
                )
                temp.flush()
                guard(
                    not path.is_symlink()
                    and (path.read_bytes() if path.exists() else None) == original,
                    "Claude 설정이 변경되었습니다. 다시 확인해 주세요.",
                )
                os.replace(temp.name, path)
            finally:
                Path(temp.name).unlink(missing_ok=True)


def build(stage, work):
    content = stage / "Contents"
    binary = content / "MacOS" / "PeerRoom"
    portable = content / "Resources" / "peer-link.pyz"
    binary.parent.mkdir(parents=True)
    portable.parent.mkdir()
    (portable.parent / "PeerRoom.icns").write_bytes((SOURCE / "src/PeerRoom.icns").read_bytes())
    (content / "Info.plist").write_bytes(
        plistlib.dumps(
            {
                "CFBundleIconFile": "PeerRoom.icns",
                "CFBundleIdentifier": BUNDLE,
                "CFBundleName": NAME,
                "CFBundleExecutable": binary.name,
                "CFBundlePackageType": "APPL",
                "CFBundleVersion": "9",
                "PeerPython": sys.executable,
                "CFBundleShortVersionString": package_version(SOURCE / "src/peer"),
                "LSMinimumSystemVersion": "14.0",
                "NSHighResolutionCapable": True,
            }
        )
    )
    portable.write_bytes(f"#!{sys.executable} -I\n".encode())
    with zipfile.ZipFile(portable, "a", compression=zipfile.ZIP_DEFLATED) as archive:
        for name in PYTHON:
            file = SOURCE / "src" / name
            compile(file.read_bytes(), name, "exec")
            archive.write(file, name)
    portable.chmod(0o700)
    arch = platform.machine()
    guard(arch in ("arm64", "x86_64"), "이 Mac의 아키텍처를 확인해 주세요.")
    subprocess.run(
        [
            "/usr/bin/xcrun",
            "--sdk",
            "macosx",
            "swiftc",
            "-parse-as-library",
            "-O",
            "-target",
            arch + "-apple-macosx14.0",
            "-module-cache-path",
            str(work / "cache"),
            *(str(SOURCE / "src" / name) for name in SWIFT),
            "-o",
            str(binary),
        ],
        check=True,
    )
    subprocess.run(
        ["/usr/bin/codesign", "--force", "--sign", "-", str(stage)], check=True
    )
    subprocess.run(
        ["/usr/bin/codesign", "--verify", "--strict", str(stage)], check=True
    )


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    choice = parser.add_mutually_exclusive_group()
    choice.add_argument("--export", type=Path)
    choice.add_argument("--install", action="store_true")
    choice.add_argument("--stage-only", action="store_true", help=argparse.SUPPRESS)
    choice.add_argument("--remove-hook", action="store_true")
    parser.add_argument("--claude-hook", action="store_true")
    args = parser.parse_args()
    os.umask(0o077)
    if args.export:
        export(args.export)
        return
    guard(os.getuid() != 0, "관리자 권한 없이 본인 계정으로 실행하세요.")
    ready()
    if args.remove_hook:
        guard(not (ROOT / "room-auto").exists(), "먼저 앱에서 자동 참여를 꺼 주세요.")
        hook(Path.home(), remove=True)
        return
    guard(
        sys.platform == "darwin" and int(platform.mac_ver()[0].split(".")[0]) >= 14,
        "macOS 14 이상이 필요합니다.",
    )
    guard(
        sys.version_info >= (3, 10)
        and ssl.HAS_TLSv1_3
        and os.access("/usr/bin/openssl", os.X_OK)
        and not any(c.isspace() for c in sys.executable),
        "Python 3.10 이상과 TLS 1.3이 필요합니다.",
    )
    guard(
        not (SOURCE / "src").is_symlink() and not (SOURCE / "src/peer").is_symlink(),
        "소스 폴더를 확인해 주세요.",
    )
    for name in SWIFT + PYTHON + ("PeerRoom.icns",):
        file = SOURCE / "src" / name
        guard(
            file.is_file() and not file.is_symlink(),
            "필요한 파일을 확인해 주세요. " + name,
        )
    subprocess.run(
        ["/usr/bin/xcrun", "--find", "swiftc"], check=True, capture_output=True
    )
    print("설치 가능", APP)
    if args.stage_only:
        # The running app verifies this bundle and swaps it in after the build.
        guard(not os.path.lexists(SOURCE / APP.name), "빌드할 위치가 비어 있지 않습니다.")
        with tempfile.TemporaryDirectory(prefix=".peer-build-", dir=SOURCE) as work:
            build(SOURCE / APP.name, Path(work))
        return
    if not args.install:
        return
    APPS.mkdir(exist_ok=True, mode=0o700)
    with tempfile.TemporaryDirectory(prefix=".peer-build-", dir=APPS) as work:
        stage = Path(work) / APP.name
        backup = Path(work) / "previous"
        build(stage, Path(work))
        ready()
        if APP.exists():
            APP.rename(backup)
        try:
            stage.rename(APP)
            subprocess.run(
                [str(Path.home() / PROGRAM), "room"],
                input=b'{"action":"refresh"}',
                env={"HOME": str(Path.home()), "PATH": os.defpath},
                check=True,
                timeout=10,
            )
            if args.claude_hook:
                hook(Path.home())
        except BaseException:
            if APP.exists() and not stage.exists():
                APP.rename(stage)
            if backup.exists():
                backup.rename(APP)
            raise
    print("설치 완료", APP)


if __name__ == "__main__":
    main()
