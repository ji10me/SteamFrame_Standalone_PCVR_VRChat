# 監査できるリリースビルド

**日本語** | [English](REPRODUCIBLE_BUILDS.en.md)

リリースのバイナリはすべて、GitHub Actionsが、固定した上流ソースから、Valveのビルド用コンテナー（ダイジェスト固定）の中でビルドします。
ビルドは、同じワークフローの中で、同じイメージの別々の2つのランナーVMで2回行い、2回の結果がバイト単位で一致しなければ失敗します。これで、時刻・ホスト・CPU・ビルドの並列数がバイトに紛れ込むことは検出できますが、ワークフローが侵害されていることは検出できません。
リリースのファイルにはGitHubのビルド来歴証明（attestation）が付き、対応ソースも同じリリースに添付します。
このページは、誰を信頼する必要があるか、リリースを監査するために何を読めばよいか、リリースをどう確認するかを説明します。
ソフトウェアが動作すること、安全であることを保証するものではありません。リリースを確認するには[リリースを確認する](#リリースを確認する)へ進んでください。それより前の節は、ビルドに入るものを監査するためのものです。

## 誰を信頼する必要があるか

| | Windowsからの導入（`FrameSetup.exe`） | Linuxからの導入（`frame-payload.zip`） |
|---|:---:|:---:|
| **Valve**: すべてをビルドするSDKコンテナー、Proton・Wine・OpenVRのソース、FrameにすでにあるSteam・Proton・FEX | はい | はい |
| **GitHub**: ワークフローの実行、来歴証明の署名、ソースとリリースの保管 | はい | はい |
| **Microsoft**: Windows本体と、`FrameSetup.exe`に入っているWin32-OpenSSHのバイナリ | はい | **いいえ** |
| SFVRの作者、DXVK-DFRの作者、FEXフォークの作者、パッチの作者 | **いいえ** | **いいえ** |

最後の行の人たちは信頼しません。代わりに、その人たちが変更した部分を監査します（次の節）。
Linuxからの導入は`FrameSetup.exe`もOpenSSHも使いません。Frameに届くもの（DXVK・`mf.dll`・GStreamer plugin・FEX・インストーラーのスクリプト）は、Valveのコンテナーの中で固定したソースからビルドされ、Microsoftだけが出どころの入力を含みません。

## 読む必要があるもの

これ以外は、固定した上流ソース（コミットIDまたはSHA-256）かValveのコンテナーです。

1. **このリポジトリのパッチ**（3ファイル、456行）。いずれも上流の元のソースに`patch -p1 --fuzz=0`で当てます。取得できる公開の上流がないため、リポジトリに置いています。

   | ファイル | 当てる先 | 行数 |
   |---|---|---:|
   | [`patches/wine-mf-audio-rate-resume/rate-resume.patch`](../patches/wine-mf-audio-rate-resume/rate-resume.patch) | Valve Wineの`dlls/mf/sar.c`（`mf.dll`） | 27 |
   | [`patches/gstreamer-iris-drain-restart/frame-iris-compat.patch`](../patches/gstreamer-iris-drain-restart/frame-iris-compat.patch)、続いて | `gst-plugins-good` 1.22.0のV4L2 plugin | 374 |
   | [`patches/gstreamer-iris-drain-restart/lifecycle-errors.patch`](../patches/gstreamer-iris-drain-restart/lifecycle-errors.patch) | 同上（上のパッチの後） | 55 |

   （同じディレクトリの`restart-after-drain.patch`は過去の試験用です。適用しません。）
2. **第三者のフォークが変更している部分**。DXVK-DFRとFEXのEACフォークは、フォークの固定コミットをそのままビルドします。
   固定した2つのコミットの`git diff <基点> <フォーク>`（どちらもそれぞれのリポジトリから取得します）で、公式との違いがそのまま分かります。

   | フォーク（固定コミット） | 公式の基点（固定コミット） | 差分の大きさ |
   |---|---|---|
   | [`ji10me/dxvk-steam-frame-dfr`](https://github.com/ji10me/dxvk-steam-frame-dfr) `6f6ca528…` | [`doitsujin/dxvk`](https://github.com/doitsujin/dxvk) `0cfe0898…` | 5コミット、40ファイル、+3241/−162 |
   | [`StonkGuy/FEX`](https://github.com/StonkGuy/FEX) `6effd238…`（EAC） | [`FEX-Emu/FEX`](https://github.com/FEX-Emu/FEX) `14c92681…`（FEX-2610。Valveの`proton_11.0`が固定しているコミット） | 136コミット、279ファイル、+14588/−372 |

   リリースをビルドする前に、`scripts/release/check-pins.sh`が、基点が言われているとおりの公式コミットであること（DXVKは`doitsujin/dxvk`の`master`上にあること、FEXはValveの`proton_11.0`が固定しているコミットであること）、
   フォークが基点の子孫であること、フォークが`.gitmodules`もsubmoduleの固定も変更していないこと（つまりsubmoduleはすべて公式プロジェクトのものであること）を検査します。
   DXVKの差分には、第三者のプロジェクトに由来するDFR（動的な中心窩レンダリング）の処理が含まれます。
   FEXの差分は、変更行の約7割がフォーク自身のテスト（`eac-tests/`）で、約4分の1がバイナリになるコードの`Source/`と`FEXCore/`です。
3. **ビルド・パッケージ・検証を行うワークフローとコード**。合計およそ1,700行で、リリースのビルドで動くのはこれだけです。
   - `.github/workflows/release.yml`
   - `scripts/release/`: `pins.txt`（外部の入力のすべて。次の節）、`build-{dxvk,wine-mf,gstreamer,fex}.sh`と`inner/*.sh`（コンテナー内で動く部分）、`pack_fex.py`、`lib.sh`、`check-pins.sh`、`record.py`（ビルドの記録）、`package.sh`、`notes.sh`。検証とローカルでの再ビルドには`verify.sh`・`build-all.sh`・`compare.py`
   - `installer/build_windows.py`・`installer/prebuilt_fex.py`: ビルドの出力からキットと`FrameSetup.exe`を組み立てる

キットのそれ以外のファイル（インストーラーのスクリプト・`setup.cpp`・補助ツール・ライセンス）は、このリポジトリのファイルのコピーです。`verify.sh`は、リポジトリからキットを組み立て直して比べます。
これらはPCやFrameで動く、SFVR作者のコードです。このページはそれが無害であるとは言いません。同じリポジトリ（とリリースの`repository.tar`）で読めます。
インストール中にFrameは、キットの`support/`にあるソースから、いくつかの小さなプログラム（視線ブリッジ・OpenVR統計・Vulkanのアダプターと検査プログラム）を、Frame自身のclangでビルドします。これらはCIのバイナリではなく、ソースは他のキットのファイルと同じく`MANIFEST.json`に載っています。

## 何から何をビルドするか

| 部品 | ソース | パッチ | ビルド用イメージ | 再現できるか |
|---|---|---|---|---|
| DXVK-DFR `d3d11.dll`・`dxgi.dll` | `ji10me/dxvk-steam-frame-dfr` `6f6ca528…`（固定した6つのsubmoduleを含む） | なし（フォークをそのままビルド） | `sdk/x86_64-llvm` | はい |
| Wine `mf.dll` | `ValveSoftware/wine` `89728752…`（Proton Experimental `20261123b`のWine） | `rate-resume.patch` | `sdk/x86_64-llvm` | はい |
| GStreamer V4L2 plugin `libgstvideo4linux2.so` | `GStreamer/gstreamer` タグ`1.22.0`（`f13c65d9…`） | `frame-iris-compat.patch`、`lifecycle-errors.patch` | `sdk/x86_64-llvm` | はい |
| FEX `runtime.tar.xz`（aarch64） | `StonkGuy/FEX` `6effd238…`（固定した8つのsubmoduleを含む） | なし（フォークをそのままビルド） | `sdk/arm64-llvm`（aarch64のランナー） | はい |
| `FrameSetup.exe`・`frame-payload.zip`・配布ZIP | このリポジトリ | なし | `sdk/x86_64-llvm`（llvm-mingw） | はい |

イメージは、ValveのSteam Runtime SDKコンテナーです（`registry.gitlab.steamos.cloud/proton/steamrt4/sdk/…`、タグ`4.0.20260714.251823-0`。ValveのProtonが固定しているタグです）。`scripts/release/pins.txt`にダイジェストで固定しています。
ただし、Protonがビルドに使うイメージそのものではありません。Protonの`Makefile.in`は、arm64には`sdk/arm64-llvm`（ここではFEXに使います）を、x86_64には`sdk/x86_64`を選びます。ここでx86の部品をビルドする`sdk/x86_64-llvm`は、Valveが同じタグで公開している別のバリアントです。
LLVM 22.1.8・llvm-mingw 20260721・meson・ninja・cmake・glslangなどのビルドツールが入っています。ビルド中に何かを導入することはありません。
すべてを検証するには、2つのイメージ（ディスク上でおよそ6.0 GBの`x86_64-llvm`と5.3 GBの`arm64-llvm`）が必要です。

### ValveのProtonがビルドするものより古い基点

3つの部品は、ValveのProton（Frameにあるものと同じ、Proton Experimental `20261123b`のコミット`78669afa…`）がビルドするものより古い基点からビルドします。
フォークやパッチが前提としているものをそのままビルドし、新しい基点へは動かしません。

| 部品 | ビルドする元 | ValveのProtonの固定 | この基点にしている理由 |
|---|---|---|---|
| DXVK `d3d11.dll`・`dxgi.dll` | `doitsujin/dxvk` `0cfe0898…`とDFRフォークの5コミット | `9e57fa0b…`: **77コミット新しい**。5つのsubmoduleのうち2つ（`dxbc-spirv`・`libdisplay-info`）の固定も異なる | `0cfe0898…`はDFRフォークが分岐したコミット（公式との共通祖先）です。フォークをそのままビルドします |
| GStreamer V4L2 plugin | 公式タグ`1.22.0`と2つのパッチ | タグ`1.22.5`（`bf6ce1d6…`）: **429コミット新しい** | パッチは1.22.0のV4L2デコーダー向けに書かれ、`--fuzz=0`で当てます。この工程は1.22.5では試験していません |
| FEX `runtime.tar.xz` | `FEX-Emu/FEX` `14c92681…`（FEX-2610。Valveの`proton_11.0`が固定しているコミット）とEACフォークの136コミット | `727948a5…`: **255コミット新しい** | EACフォークはFEX-2610を基にしています。フォークをそのままビルドします |

Wine（`mf.dll`）はValveと同じコミット（`89728752…`）です。他の部品の基点を新しくするのは、フォークやパッチの作者が行う変更で、この工程ではできません。
基点が古いことがVRの動作にどう影響するかは、Frameで試験することで、この検証では示せません。

## ここではビルドしない入力（残る信頼）

いずれも`scripts/release/pins.txt`かインストーラーのコードに、SHA-256またはコミットIDで固定しています。

| 入力 | 出どころ | 固定の方法 | ビルドしない理由 |
|---|---|---|---|
| SDKコンテナー | Valve（`registry.gitlab.steamos.cloud`） | イメージのダイジェスト | 信頼するツールチェーンそのものです。ソースはValveが公開していますが、ここでは再ビルドしません |
| Win32-OpenSSH 10.4.0.0p1-Preview（`ssh.exe`・`ssh-keygen.exe`・`libcrypto.dll`） | Microsoft（`PowerShell/Win32-OpenSSH`） | 公式ZIPのSHA-256 | Windows用インストーラーだけが使います。Microsoftはバイナリしか配布していません |
| `openvr.h`とそのライセンス（OpenVR 2.15.6） | Valve（`ValveSoftware/openvr`） | 2つのファイルのSHA-256（コミット`09240643…`） | ヘッダーのみです |
| `installer/compatibility.json` | Frameで記録 | リポジトリ内のファイル | インストーラーが受け入れる、ValveのFEX-Emuツールと標準ProtonのファイルのSHA-256です。作り直し方は[`installer/REBUILD.md`](../installer/REBUILD.md)にあります |
| Linuxのライセンス文（GPL-2.0・Linux-syscall-note） | `torvalds/linux` | SHA-256（コミット`e0d8e8de…`） | FEXのDRMヘッダーが参照する文書です |

FEXがValve自身のものと違う点: Frameにある`FEX-Emu`（LinuxのFEX）はValveが非公開の工程でビルドしており、Protonの公開ビルド手順が作るのはFEXのWindows側DLLだけです。
そのためリリースのFEXは、フォークを、Valveのコンパイラーのイメージの中で（`scripts/release/inner/fex.sh`。cmakeのオプションはこのリポジトリの`scripts/build-fex-stage.sh`と同じ）ビルドします。「限界」も参照してください。

## リリースを確認する

以下の`REPO`は、そのリリースを**公開した**リポジトリです。このプロジェクトのリリースなら`ji10me/SteamFrame_Standalone_PCVR_VRChat`です。フォークでビルドしたリリースのattestationは、そのフォークにあります。
attestationの検索には、`gh`にログイン（`gh auth login`）している必要があります。GitHubは、公開していないリポジトリを指定した場合も、ファイルが改変されている場合も、同じ`HTTP 404`だけを返します。404が出たら、まず`REPO`を確認してください。
attestationが付くのは、ワークフローがビルドしたリリースだけです。v0.3.8-alphaとそれ以前のリリースには付いていません。

**1. 来歴（`gh`だけで可能、ビルド不要）**。リリースのすべてのファイルと、配布ZIPの中の`FrameSetup.exe`には、`REPO`の`release.yml`が、このタグとこのコミットについて作ったattestationが付いています。

```sh
REPO=ji10me/SteamFrame_Standalone_PCVR_VRChat    # リリースを公開したリポジトリ
TAG=<タグ>
gh release download "$TAG" -R "$REPO" -D release
(cd release && sha256sum -c SHA256SUMS)
unzip -p release/SteamFrame-PCVR-VRChat-Setup-Windows-alpha.zip FrameSetup.exe >FrameSetup.exe
COMMIT=$(git ls-remote --tags "https://github.com/$REPO" "$TAG" "$TAG^{}" | tail -n1 | cut -f1)   # タグが指すコミット
for f in release/* FrameSetup.exe; do
  gh attestation verify "$f" -R "$REPO" --signer-workflow "$REPO/.github/workflows/release.yml" \
    --source-ref "refs/tags/$TAG" --source-digest "$COMMIT" >/dev/null || { echo "NOT attested: $f"; break; }
  echo "attested: $f"
done
```

ループは、有効なattestationのないファイルで止まり、理由は`gh`が表示します（タグやコミットが違う場合は、そのメッセージに書かれます）。
キット（`frame-payload.zip`）の`payload/BUILD.json`には、各バイナリのSHA-256、ソース（リポジトリと完全なコミットID）、パッチ、ビルドしたコンテナーを記録しています。
キットの中のバイナリは、1つずつにはattestationがありません。`sha256sum`で`payload/BUILD.json`と照合してください。このファイルはリリースの`BUILD.json`とバイト単位で同じで（`unzip -p release/frame-payload.zip payload/BUILD.json | cmp - release/BUILD.json`）、リリースの`BUILD.json`にはattestationがあります（上のコマンド）。

ワークフローはリリースのすべてのファイルをまとめて1つのattestationにするため、1つのファイルのattestationで、ほかのファイルも確認できます。証明を手元に残す場合や、GitHubへのログインやネットワーク接続なしで確認する場合は、ログインした`gh`で一度保存し（`gh attestation download release/BUILD.json -R "$REPO"`が`sha256:<ダイジェスト>.jsonl`を作り、`gh attestation trusted-root >trusted_root.jsonl`がSigstoreの信頼ルートを保存します）、上のコマンドに`--bundle sha256:<ダイジェスト>.jsonl --custom-trusted-root trusted_root.jsonl`を付けて確認します。
リリースには、このbundleを別のファイルとしては含めません。リリースのファイルは、再ビルドが作るものと同じ集合のままです。

**2. 再ビルドして比較（Docker・`gh`・`git`・`python3`が必要）**。リリースのタグをクリーンにチェックアウトして実行します。

```sh
git checkout "$TAG"
scripts/release/verify.sh --repo "$REPO" "$TAG"
```

`verify.sh`は、リリースをダウンロードし、手順1をすべてのファイルについて（このタグとコミットに結び付けて）繰り返し、CIと同じスクリプト・同じコンテナーで部品を再ビルドし、そこからキット・`FrameSetup.exe`・各ZIP・ソースtar・`BUILD.json`を組み立てて、すべてのファイルがリリースとバイト単位で一致することを求めます。
FEXはaarch64でのみネイティブにビルドします（GitHubのarm64ランナーで約5分）。aarch64でないマシンでは`SFVR_FEX_EMULATED=1`を付けます。qemu-user上でarm64コンテナーが動き、16コアのPCで約13分かかりました（検証全体で約18分）。バイト単位で一致した結果は、エミュレーションでも検証として数えられます。イメージ・ソース・手順が同じだからです。aarch64用のqemu-userのbinfmtハンドラー（`F`フラグ付き）が必要です（ディストリビューションの`qemu-user-static`パッケージ、または`docker run --privileged --rm tonistiigi/binfmt --install arm64`）。

**後から確認する場合**。再ビルドはブランチ名もタグ名も解決せず（コミットはID、ファイルはSHA-256、イメージはダイジェストで取得します）、`verify.sh`は`check-pins.sh`を実行しません。そのため、あとから上流のブランチが書き換えられても、再ビルドのバイトは変わりません。
ただし、それらのコミットIDをGitHubが配信し続けること、固定したイメージとファイルをレジストリとダウンロード先が配信し続けることは必要です。リリースのソースtarにも同じソースtreeが入っていますが、`verify.sh`は自動ではそちらに切り替えません。
`pins.txt`の`on=`・`valve=`・`fork-of=`の主張を確かめるのは`check-pins.sh`だけで、あとから上流のブランチが書き換えられていると、古いリリースの固定に対しては失敗することがあります。

| オプション・環境変数 | 意味 |
|---|---|
| `--repo OWNER/REPO` | リリースを公開したリポジトリ（既定: `ji10me/SteamFrame_Standalone_PCVR_VRChat`） |
| `--release-dir DIR` | `gh release download`の代わりに、ダウンロード済みのリリースを使います。下書きのリリース、削除したリリース、タグの実行のartifact（下記）など |
| `--work DIR` | すべての書き込み先（既定: `./verify-<タグ>`）。ここに約2 GB、ほかに2つのイメージが必要です |
| `SFVR_CACHE` | 固定したダウンロードのキャッシュ先（既定: `~/.cache/sfvr-release`）。使うたびに、固定したSHA-256と照合します |
| `SFVR_DOCKER_ARGS` | ビルド用コンテナーへの追加オプション。例: `'--memory=8g --cpus=8'` |
| `JOBS` | コンテナー内のビルドの並列数（既定: 全CPU）。結果は並列数に依存しません |

実行（run）のartifactを確認するには、たとえば下書きのままのリリースや削除したリリースのタグの実行について、次のようにします（artifactには期限があります。部品のartifactは14日、`dist-a`はGitHubの既定の90日です）。

```sh
gh run download <run-id> -R "$REPO" -n dist-a -D dist-a
scripts/release/verify.sh --repo "$REPO" --release-dir dist-a/release "$TAG"
```

attestationが付くのはタグの実行だけです。ブランチやプルリクエストの実行のartifactにはattestationがないため、`verify.sh`は手順1で止まります。それらは手順3で手動で比較してください。

**3. 手で行う場合**。`scripts/release/build-all.sh --out DIR --work DIR`はCIと同じ手順ですべてをビルドし、`python3 scripts/release/compare.py <リリースのディレクトリ> DIR`はその結果をダウンロードしたリリースと比べます（`verify.sh`が手順1の後で行うことです）。`scripts/release/check-pins.sh`は、`pins.txt`にある固定値の出どころの主張を確かめ直します。`valve=`（ValveのProtonコミットのgitlinkと一致すること）、`on=`（そのコミットが、公式リポジトリの指定したブランチまたはタグ、たとえばValveの`experimental-11.0-20261123b`やGStreamerの`1.22.0`にあること）、`fork-of=`（フォークが公式の基点の子孫で、submoduleを変更していないこと）です。
各ビルドスクリプトは、実行内容を表示し、部品ごとの`components/*.json`とキットの`BUILD.json`に記録します。

## ビルドを再現できるようにしている方法

- 外部の入力は、完全なコミットIDまたはSHA-256で取得します（`pins.txt`）。submoduleは、固定したフォークまたはタグ自身が固定しているコミットから取得し、取得したtreeに`.git`は残しません。
- ビルドは固定したコンテナーの中で、ネットワークなし・リポジトリと入力は読み取り専用・固定パス（`/work/src/…`・`/work/build/…`）で行い、パスは`-ffile-prefix-map`で消します。
- `SOURCE_DATE_EPOCH`はビルドするコミットのコミット時刻です。PEのタイムスタンプ（lld）・アーカイブの時刻・FEXの`__DATE__`/`__TIME__`に使います。デバッグ情報は削除し、`git describe`に由来するバージョン文字列は固定します。
- アーカイブ（ソースツリー・ソースバンドル）は、ビルドを実行するマシンの`tar`・`xz`ではなく、固定した同じコンテナーの中で（`scripts/release/inner/archive.sh`）、名前順・所有者と時刻を固定・単一スレッドの`xz`で作ります。
- `release.yml`は、各部品を別々の2つのランナーVMで2回（2回目は`JOBS`を変えて）ビルドし、それぞれからキットを組み立てて、すべての出力とリリースのファイルが一致しなければ失敗します。

## 限界

- **ソフトウェアについては何も保証しません。** バイト単位で一致することは、バイナリの出どころを示すだけです。ソース・フォーク・パッチが無害であること、VRが動くことは示しません。
- **GitHubとそのランナーを信頼します。** ワークフローが侵害されると、不正なバイトに対しても正しいattestationが付き、同じイメージの2つのランナーVMでの2回のビルドも一致します。`release.yml`を読むことと、自分で再ビルドすることが、この危険を抑えます。
- **gitのソースの固定はSHA-1のコミットIDです。** リリースには、使ったtreeそのもの（`SteamFrame-PCVR-VRChat-source.tar`）が入り、`BUILD.json`にそのSHA-256を記録します。
- **Valve自身のFEXは公開ソースから再ビルドできません**（上記）。リリースのFEXは、固定したフォークをValveのコンパイラーのイメージでビルドしたものです。コンパイル対象のCPUは`pins.txt`の1行（`fex-tune-cpu`、現在は`cortex-a720`、`-mcpu`として渡します）で決まり、コンパイラーはそのコアのARMv9.2-Aの拡張命令（アトミック命令・ドット積・SVE2など）を使うことがあります。Frameの8コアは、これらを含む共通の機能セットを報告しますが、他のARM機器にはない場合があります。Valve自身のFEXと同じように動くかは、Frameで試験することで、この検証では示せません。
- **再現できるとは、同じ入力・同じ手順・同じコンテナーなら同じバイトになる、という意味です。** コンパイラーやイメージが違えばバイトも変わります。イメージをダイジェストで固定しているのはそのためです。各部品のビルドは最近のPCで数分です。

## メンテナー向け: リリースの作り方

1. インストーラーのバージョン文字列を更新してマージします。固定する値が変わる場合は`pins.txt`を更新します（`check-pins`ジョブが最初に`scripts/release/check-pins.sh`を実行します。上の手順3を参照。固定先のブランチをValveが書き換えた場合や、フォークが基点の子孫でなくなった場合は、固定を動かすまで実行が失敗します）。
2. タグをプッシュ（`git tag -a vX.Y.Z-alpha && git push origin vX.Y.Z-alpha`）するか、ワークフローを手動実行して「Use workflow from」でそのタグを選びます（タグのプッシュでワークフローが始まらなかった場合も、後者で実行できます）。CIがビルド・比較・attestationを行い、すべてのファイルとSHA-256の表を付けた**下書き**のリリースを作ります。
3. 下書きの目印の行の上に変更点を書き、添付ファイルを確認して公開します。自動では公開されません。
4. ブランチへのプッシュ・ブランチでの手動実行・プルリクエストは、公開もattestationもせずにビルドとartifactのアップロードだけを行います（フォークからのプルリクエストには書き込み権限のトークンがありません）。このリポジトリのブランチからのプルリクエストはプッシュの実行で1回だけビルドし、`pull_request`の実行はフォークからのプルリクエストだけをビルドします。
