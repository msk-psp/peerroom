# 업데이트 패키지 빌드와 검증

버전은 `scripts/agent_collaboration/__init__.py`에서 올립니다. 메인 앱의 `peer/build-room.sh`와 Link의 `link_kit.py`에서 각 `CFBundleVersion`도 올립니다. 공개할 커밋을 확인한 뒤 깨끗한 작업 폴더에서 아래 명령을 실행합니다.

```sh
python3 tools/package-release.py dist
swiftc -D PEER_UPDATE_TESTS -parse-as-library -target "$(uname -m)-apple-macosx14.0" \
  scripts/agent_collaboration/peer/*.swift tests/UpdateChecks.swift -o /tmp/peer-update-checks
/tmp/peer-update-checks dist
(cd dist && shasum -a 256 -c SHA256SUMS)
```

출력 폴더는 새 경로를 사용합니다. 서명 검증, 다른 앱의 ZIP과 잘못된 버전 거부, 실패 시 이전 앱 복원을 확인합니다. Link는 압축을 풀고 `python3 -I install.py --stage-only`로 별도 빌드를 확인할 수 있습니다. 이 명령은 압축을 푼 위치에만 앱을 생성합니다.

버전과 같은 `vX.Y.Z` 태그로 GitHub Release 초안을 만듭니다. 아래 네 파일의 이름을 유지하고 모두 업로드한 뒤 각 SHA-256을 대조합니다. 정식 배포할 때만 최신 릴리스로 공개합니다.

- `Peer-Room-macOS-universal.zip`은 Apple Silicon과 Intel용 앱입니다.
- `Peer-Room-Link.zip`은 Link 소스와 설치 도구입니다.
- `PeerRoom-update.json`은 버전과 두 ZIP의 SHA-256을 담은 서명된 배포 정보입니다.
- `SHA256SUMS`는 수동 다운로드 확인용입니다.

서명에는 배포용 Mac의 `~/.config/peerroom-release/signing.key`를 사용합니다. 이 키는 앱이나 저장소, 릴리스에 포함하지 않습니다. 파일 권한은 소유자만 읽고 쓸 수 있는 `0600`으로 유지하세요. 서명 도구는 기존 앱의 공개키와 일치하지 않는 키를 거부합니다.

`swift tools/sign-release.swift --init`은 독립된 새 배포판을 처음 만들 때만 사용합니다. 기존 배포판의 개인키를 잃어버리거나 교체하면 새 공개키를 포함한 버전을 수동으로 설치해야 합니다. 키가 없을 때 임의로 재생성하지 마세요.
