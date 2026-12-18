# このパッケージの外部部品

独自のインストーラーは同梱LICENSEのMITライセンスです。配布時は元作者の名前を含む著作権表示と、ライセンス全文を残してください。
第三者部品のライセンスが与える利用・複製等の権利を、この独自条件で制限しません。

## バイナリの作り方・対応ソース・確認方法

同梱するビルド済みバイナリは、`d3d11.dll`・`dxgi.dll`・`mf.dll`・GStreamerのV4L2 plugin・FEXのARM64 Runtimeです。
これらは、リリースごとに**GitHub Actionsが、固定した上流ソースとこのリポジトリのパッチから、Valveが配布するSteam Runtime SDKコンテナー（ダイジェスト固定）の中でビルド**したものです。
作者のPCでビルドしたバイナリは含みません。

- **来歴の記録**: 導入パッケージの`payload/BUILD.json`に、各バイナリのSHA-256、元になったソース（リポジトリと完全なコミットID）、
  適用したこのリポジトリのパッチ、ビルドに使ったコンテナーのダイジェストを記録しています。
  EXEのビルドは、この記録のSHA-256と実際に収録するバイナリが一致しなければ中止します。
  Frameでは、導入の前に`MANIFEST.json`で`BUILD.json`を含む全ファイルのSHA-256を検査します。
- **対応ソース**: 同じリリースに添付された`SteamFrame-PCVR-VRChat-source.tar`です。
  このリポジトリのgit archive（パッチ・ビルドスクリプト・インストーラー）と、固定した上流ソースtreeの一式を収録します。
  EXEや導入パッケージにはソースを重複して収録しません。ビルドに使ったパッチだけは、リポジトリでのパスのまま、パッケージの`payload/sources/patches/`にも入っています。
- **作成元の確認**: リリースのファイルとFrameSetup.exe（配布ZIPの中のファイル）にはGitHubのビルド来歴証明（attestation）が付きます（ワークフローがビルドしたリリースだけです。v0.3.7-alphaなどそれ以前のリリースには付きません）。
  確認のコマンド（`gh attestation verify`）は、各リリースの説明に記入済みで載っています。
- **再ビルドして比べる**: `scripts/release/verify.sh --repo <OWNER/REPO> <タグ>`は、来歴証明を確認したうえで、同じ固定コンテナーで再ビルドし、
  リリースのファイルとバイト単位で比較します（FEXのビルドにはaarch64のホスト、またはqemu上で動かす`SFVR_FEX_EMULATED=1`が必要です）。
  手順と限界は[再現ビルド検証](https://github.com/ji10me/SteamFrame_Standalone_PCVR_VRChat/blob/main/docs/REPRODUCIBLE_BUILDS.md)・
  [English](https://github.com/ji10me/SteamFrame_Standalone_PCVR_VRChat/blob/main/docs/REPRODUCIBLE_BUILDS.en.md)を見てください。
- **読む範囲**: 上流のソース本体はコミットIDで特定できるため、確認が必要なのは、このリポジトリのパッチ、
  フォークの公式ベースとの差分（フォークのリポジトリで、`pins.txt`のベースのコミットとの`git diff`）、ワークフローとビルドスクリプトです。
  ベースが公式のコミットであること、フォークがその子孫でサブモジュールを変えていないことは、`scripts/release/check-pins.sh`が確認します。
  固定値の一覧は、対応ソースの中の`scripts/release/pins.txt`です。

## 部品ごとの出どころ

- **DXVK/DFR**（`d3d11.dll`・`dxgi.dll`）: Zlib/MIT等のライセンス。
  [ji10me/dxvk-steam-frame-dfr](https://github.com/ji10me/dxvk-steam-frame-dfr)の固定コミットを、パッチなしでビルドします。
  このフォークは[doitsujin/dxvk](https://github.com/doitsujin/dxvk)から分かれたものです。
  参照した上流DFRは[ReinaS-64892/dxvk](https://github.com/ReinaS-64892/dxvk/tree/dfr)です。
  上流とFrame向け改変の権利表示・元ライセンスを`licenses/`へ保持します。
- **GStreamer V4L2**（`libgstvideo4linux2.so`）: LGPL-2.1-or-later。
  [GStreamer 1.22.0](https://github.com/GStreamer/gstreamer/tree/1.22.0)に、このリポジトリの
  `patches/gstreamer-iris-drain-restart/`の`frame-iris-compat.patch`と`lifecycle-errors.patch`を当ててビルドします。COPYINGを`licenses/`へ保持します。
- **Wine Media Foundation**（`mf.dll`）: LGPL-2.1-or-later。
  Proton Experimentalが固定している[ValveSoftware/wine](https://github.com/ValveSoftware/wine)のコミットに、このリポジトリの
  `patches/wine-mf-audio-rate-resume/rate-resume.patch`を当ててビルドします。COPYING.LIBを`licenses/`へ保持します。
- **FEX**（`runtime.tar.xz`内のARM64 Runtime）: 上位MIT。FEXCoreと各依存部品には各元ライセンスが適用されます。
  [StonkGuy/FEX](https://github.com/StonkGuy/FEX)（EAC対応のフォーク）の固定コミットを、パッチなしでGitHub ActionsのARM64ランナーでビルドします。
  このフォークは[FEX-Emu/FEX](https://github.com/FEX-Emu/FEX)から分かれたものです。
  OSの共有FEXを上書きせず、専用配置へ展開します。FEX本体の長いコンパイルを初回導入から省きます。
  アーカイブ内の`PREBUILT.json`に、ソースのコミット・submoduleのコミット・各部品のSHA-256を記録します。個人のPrefixや実機ログは含めません。
  上位MIT・FEXCoreと各依存部品のライセンス原文を`licenses/FEX/`と外側の`THIRD_PARTY_LICENSES.txt`に保持します。
  libc・libstdc++などOSの共有ライブラリーは同梱せず、受取人のFrameのものを使います。
- **OpenVR**: Valveの公開ヘッダー`openvr.h`と元LICENSEを、固定したコミットのファイルのまま同梱します。
  ビルドはせず、EXEのビルド時にヘッダーのSHA-256を検査します。Frameの既存native libraryとリンクします。
  [ValveSoftware/openvr](https://github.com/ValveSoftware/openvr)。
- **WindowsアプリのC++ランタイム**: LLVM/LLVM-MinGWの静的ランタイムを使います。EXEもSteam Runtime SDKコンテナーのllvm-mingwでビルドします。
  Apache-2.0 with LLVM ExceptionsとMinGW-w64/winpthreads等の元のCOPYINGをpayloadの`licenses/`へ保持します。
- **Microsoft Win32-OpenSSH**: PC側の通信に使う`ssh.exe`・`ssh-keygen.exe`・`libcrypto.dll`を
  [公式10.4.0.0p1-Preview](https://github.com/PowerShell/Win32-OpenSSH/releases/tag/10.4.0.0p1-Preview)から収録。
  ビルドせず、公式ZIPをSHA-256で検査して使います。サービスのインストールやシステムのSSH設定変更はしません。
  公式ZIPのSHA256は`b67ff8becd203502190ec42ac7787c24c2cd3325ed7700485fe7a1c83d2a7957`。
  EXEから専用配置へ展開する`LICENSE.txt`・`NOTICE.txt`が適用され、OpenSSL等の権利表示も保持します。
- **SteamのFFmpeg（x86_64）**: 配布物には含めません。導入時に受取人のFrameが、x86_64版Steamクライアントのパッケージ`bins_codecs_steamrt64`を
  ValveのSteam配信元（`client-update.steamstatic.com`）から直接取得します。
  そこから`libavcodec.so.58`・`libavformat.so.58`・`libavutil.so.56`・`libavfilter.so.7`・`libvpx.so.6`だけを、確認済みSHA256と照合して専用Protonへ置きます。

## Frameで作る小さな部品

導入時に、受取人のFrameで、パッケージの`support/`にあるソース（視線ブリッジ・OpenVR統計・Vulkanの接続用アダプターと検査プログラム）をclangでビルドします。
これらはGitHub Actionsのバイナリではありません。ソースはそのままパッケージで読めます。

上記の`mf.dll`・`d3d11.dll`・`dxgi.dll`を除くProton全体、Steam、SteamVR、SteamLinuxRuntime、OSのドライバー、VRChat、EAC、ゲームPrefix、
認証情報、個人registry、ログ、アバター・動画データは配布物に含めません。
Steam部品は受取人が正規のSteamから取得したものを、その本人のFrame内だけで専用配置へ複製します。
本人によるログインや各製品の利用条件への同意は、このインストーラーでは代行しません。

## 利用許諾・来歴の取り出し方

アプリの「利用許諾・来歴」ボタンで、内蔵の許諾と、パッケージ（`frame-payload.zip`）を取り出せます。
`FrameSetup.exe`のRCDATA resource 101は通常のZIPで、`MANIFEST.json`で全ファイルのSHA256を照合できます。
リリースに添付される`frame-payload.zip`にも同じ内容があります。
配布ZIPにはEXE・独自部分の`LICENSE.txt`・外部部品のライセンス全文`THIRD_PARTY_LICENSES.txt`を置きます。
対応ソースは同じリリースの`SteamFrame-PCVR-VRChat-source.tar`にあり、配布ZIPには重複して収録しません。
