# 対応ソースと再ビルド・確認方法

同梱のビルド済みバイナリ（`d3d11.dll`・`dxgi.dll`・`mf.dll`・GStreamerのV4L2 plugin・FEXのARM64 Runtime）は、
リリースごとにGitHub Actionsが、固定した上流ソースとこのリポジトリのパッチから、
Valveが配布するSteam Runtime SDKコンテナー（ダイジェスト固定）の中でビルドしたものです。
導入パッケージ・EXEにはソースを収録しません。**対応ソースは、同じリリースに添付された`SteamFrame-PCVR-VRChat-source.tar`です。**

このファイルは導入パッケージの`payload/sources/REBUILD.md`にも入っています（リンクは絶対URLです）。

## 対応ソース（`SteamFrame-PCVR-VRChat-source.tar`）

- `repository.tar`: ビルドしたコミットのこのリポジトリ（git archive）。パッチ（`patches/`）、ビルドスクリプト（`scripts/release/`）、
  ワークフロー（`.github/`）、インストーラー（`installer/`）を含みます。
- `upstream/*.tar.xz`: 固定した上流ソースtree。ビルドコンテナーが見たものと同じ内容です（`.git`は含みません）。
- `BUILD.json`: 導入パッケージの`payload/BUILD.json`と同じ来歴の記録です。
  どのソース（完全なコミットID）・パッチ・コンテナーからどのバイナリができたか、各バイナリのSHA-256を記録します。
- `README.txt`: 上記の説明です。

固定した値（URL・コミットID・SHA-256・コンテナーのダイジェスト）の一覧は、`repository.tar`内の`scripts/release/pins.txt`です。
導入パッケージの`payload/sources/patches/`には、ビルドに使ったこのリポジトリのパッチも、リポジトリでのパスのまま入っています。

## 確認する

1. **作成元**: リリースのファイルと、配布ZIPの中のFrameSetup.exeにはGitHub Actionsのビルド来歴証明（attestation）が付きます。
   確認のコマンド（`gh attestation verify`）は、リリースの説明に記入済みで載っています（`gh auth login`でログインが必要です）。
   ワークフローがビルドしたリリースだけが対象で、それ以前のリリース（v0.3.8-alphaなど）には付きません。
2. **再ビルドと比較**: 該当タグをチェックアウトして`scripts/release/verify.sh --repo <OWNER/REPO> <タグ>`を実行します（Docker・gh・git・python3が必要）。
   来歴証明を確認したうえで、同じ固定コンテナーで再ビルドし、リリースのファイルとバイト単位で比較します。
   FEXはaarch64のホストでビルドします（それ以外では、qemu上で動かす`SFVR_FEX_EMULATED=1`）。
3. **手順・判定基準・限界**:
   [再現ビルド検証](https://github.com/ji10me/SteamFrame_Standalone_PCVR_VRChat/blob/main/docs/REPRODUCIBLE_BUILDS.md) /
   [English](https://github.com/ji10me/SteamFrame_Standalone_PCVR_VRChat/blob/main/docs/REPRODUCIBLE_BUILDS.en.md)

読む必要があるのは、次の3点です。上流ソース本体はコミットIDで特定できます。

- このリポジトリのパッチ: `patches/gstreamer-iris-drain-restart/`、`patches/wine-mf-audio-rate-resume/`。
- フォークと公式ベースとの差分: フォークのリポジトリで、`scripts/release/pins.txt`のベースのコミットとの`git diff`（DXVK-DFRは`doitsujin/dxvk`、FEXは`FEX-Emu/FEX`）。
  ベースが公式のコミットであること、フォークがその子孫でサブモジュールを変えていないことは、`scripts/release/check-pins.sh`が確認します。
- ワークフローとビルドスクリプト: `.github/workflows/release.yml`、`scripts/release/`、`installer/build_windows.py`。

## 各バイナリのビルド

ビルドはリポジトリの`scripts/release/`にあります。`build-all.sh`が全部を、次の個別スクリプトが各部品をビルドします。

- `build-dxvk.sh`: [ji10me/dxvk-steam-frame-dfr](https://github.com/ji10me/dxvk-steam-frame-dfr)の固定コミットとsubmoduleから`d3d11.dll`・`dxgi.dll`。パッチなし。
- `build-wine-mf.sh`: [ValveSoftware/wine](https://github.com/ValveSoftware/wine)の固定コミットに`rate-resume.patch`を当てて`mf.dll`。
  音声を再生速度0で開始した後に1へ戻すときの再開修正です。MF以外のWine全体は作りません。
- `build-gstreamer.sh`: [GStreamer 1.22.0](https://github.com/GStreamer/gstreamer/tree/1.22.0)に`frame-iris-compat.patch`と`lifecycle-errors.patch`を当てて、
  `libgstvideo4linux2.so`。出力pool生成・drain後の再開・失敗後のエラー伝播と状態解除の修正です。
- `build-fex.sh`: [StonkGuy/FEX](https://github.com/StonkGuy/FEX)（EAC対応のフォーク）の固定コミットとsubmoduleから、ARM64のRuntimeを`runtime.tar.xz`へ。パッチなし。
  アーカイブ内の`PREBUILT.json`にソースのコミット・submodule・各部品のSHA-256を記録します。
  元のFEXとFEXCore、依存部品のライセンスを変更せず保持してください。ソース取得時は上流の貢献規約も確認してください。
  OSの共有FEXやSteamの部品へは上書きしません。

## WindowsアプリとFrameの導入パッケージ

`package.sh`が、上のバイナリと`BUILD.json`から導入パッケージ（`frame-payload.zip`）と`FrameSetup.exe`を作ります。
実体は`installer/build_windows.py`で、`sdk-x86_64-llvm`コンテナーのllvm-mingwで、次を入力にビルドします。

- CIでビルドしたバイナリと`BUILD.json`。`BUILD.json`のSHA-256と、収録するバイナリが一致しなければビルドを中止します。
- 公式のWin32-OpenSSH（SHA-256を固定）と、Valveの`openvr.h`（SHA-256を固定）。これらはビルドせず検査して収録します。
- このリポジトリのインストーラー・`installer/compatibility.json`・ライセンス。

導入パッケージのZIPは、固定した日時・固定した並び順で作ります。FrameSetup.exeのPEタイムスタンプには`SOURCE_DATE_EPOCH`（このリポジトリのコミット時刻）を使います。
ホストのパスや時刻はバイナリに入りません。

## Frameで作る小さな部品

導入時に、受取人のFrameで、パッケージの`support/`にあるソースをclangでビルドします。
視線ブリッジ（`frame_gaze_bridge.cpp`）、OpenVR統計（`openvr_stats.cpp`）、Vulkanの接続用アダプター（`vulkan_lookup_adapter.c`）、Vulkanの検査プログラム（`vulkan_*_probe.c`）です。
これらはGitHub Actionsのバイナリではありません。

## 確認済み版の一覧（`compatibility.json`）

`installer/compatibility.json`（導入パッケージの`compatibility.json`）は、このインストーラーを試したValve配布の部品のSHA-256の一覧です。
ビルドした成果物ではなく、`BUILD.json`には含まれません。導入時の検査だけに使います。

- `standard_fex` / `standard_fex_27301661`: Steamの`FEX-Emu`（`rootfs`と`__pycache__`を除く全ファイル）。異なる版なら、推測で適用せず導入を止めます。
- `standard_proton`: `Proton - Experimental`の`proton`・`version`・`d3d11.dll`・`dxgi.dll`・`mf.dll`。異なる版は警告だけで続行します。

一覧がFrameの今の部品と一致するか確認する、読み取りだけの手順です（Frameのターミナルで、リポジトリの`installer/`を置いた場所から実行します）。
FEX-EmuやProtonが別のSteamライブラリーにある場合は、`steam`の行を直してください。
`same`と出れば一致、違いがあれば`missing`・`extra`・`changed`と名前を表示します。

```sh
python3 - installer/compatibility.json <<'EOF'
import hashlib, json, sys
from pathlib import Path

def sha(path): return hashlib.sha256(path.read_bytes()).hexdigest()

steam = Path.home() / '.local/share/Steam/steamapps/common'
fex, proton = steam / 'FEX-Emu', steam / 'Proton - Experimental'
now = {
    ('standard_fex' if (fex / 'unshare.py').exists() else 'standard_fex_27301661'): {p.relative_to(fex).as_posix(): sha(p) for p in fex.rglob('*')
                     if p.is_file() and 'rootfs' not in p.relative_to(fex).parts and '__pycache__' not in p.parts},
    'standard_proton': {n: sha(proton / n) for n in (
        'proton', 'version', 'files/lib/wine/dxvk/x86_64-windows/d3d11.dll',
        'files/lib/wine/dxvk/x86_64-windows/dxgi.dll', 'files/lib/wine/x86_64-windows/mf.dll')},
}
kit = json.load(open(sys.argv[1]))
for section in now:
    for name in sorted(set(kit[section]) | set(now[section])):
        state = ('missing' if name not in now[section] else 'extra' if name not in kit[section]
                 else 'changed' if now[section][name] != kit[section][name] else None)
        if state: print(section, state, name)
print('same' if all(now[k] == kit[k] for k in now) else 'different')
EOF
```

実機で確認した項目だけを更新してください。もう一方の FEX の一覧と、Steam クライアントから取得する5つのライブラリーの照合用ハッシュ（`steam_codecs`）も保持します。

## 上流のソース・ライセンスの取得先

- [DXVK](https://github.com/doitsujin/dxvk) / [DXVK-DFR](https://github.com/ji10me/dxvk-steam-frame-dfr) / [参照した上流DFR](https://github.com/ReinaS-64892/dxvk/tree/dfr)
- [ValveSoftware/wine](https://github.com/ValveSoftware/wine)（Wine MFの元）、[ValveSoftware/Proton](https://github.com/ValveSoftware/Proton)（固定コミットの根拠）
- [GStreamer 1.22.0](https://github.com/GStreamer/gstreamer/tree/1.22.0)
- [FEX-Emu/FEX](https://github.com/FEX-Emu/FEX) / [StonkGuy/FEX](https://github.com/StonkGuy/FEX)
- [ValveSoftware/openvr](https://github.com/ValveSoftware/openvr) / [Win32-OpenSSH](https://github.com/PowerShell/Win32-OpenSSH/releases/tag/10.4.0.0p1-Preview)

SteamやProtonなど、受取人のSteamから使う部品のソース案内・ライセンスは、その本人が取得した各配布物に従ってください。
