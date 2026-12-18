# LinuxのPCからのセットアップ

[English](LINUX_INSTALL.en.md) / [日本語README](../README.md) / [Windowsセットアップ](EASY_INSTALLER.md)

`FrameSetup.exe`と同じ導入を、LinuxのPCからSSHで行う手順です。EXEに入っているものと同じパッケージ・同じ`frame_setup.py`を、Frameの通常ユーザーとして実行します。

**状態:** アルファ版です。VRChat・Proton Experimental・Proton EasyAntiCheat Runtimeが入っていないFrameで、この手順の`check`・`install`・`uninstall`と、失敗後のやり直しを実機で確認しました。Android版の削除と補助スワップは、まだ確認していません。

各手順には **[必須]**・**[任意]** を付けています。**[任意]** は整合性の確認や事前の点検です。省いても導入できますが、実行をおすすめします。

## 用意するもの

- **FrameへのSSH接続**（ユーザー`steamos`、パスワード入力なし）。SSHの設定方法はこの文書の対象外です。rootでは導入できません。
- **Frame**
  - 自分のSteamアカウントでログイン済みで、Steamが起動している。
  - 開発者モードが有効（設定 → システム → 開発者モード）。インストーラーがSteamの設定を読み書きするために必要です。
  - VRChatを完全に終了している。
  - 空き容量が12GiB以上。インストーラーの事前検査がこの量を求めます。実際の使用量は、何も入っていない状態からで約4.5GiB（VRChat 1.2GiB、Proton Experimental 1.5GiB、専用の実行環境1.5GiB、Steamの互換データ0.4GiB）でした。VRChatのキャッシュは使うにつれて増えます。補助スワップも使うなら40GiB以上を推奨します。
  - インターネットに接続している。
- **PC:** `ssh`、`unzip`、`7z`（7-Zip）、`sha256sum`（任意）。
- Steamの規約への同意と、Steam・VRChatへのログインは、自分で行います。Frameの画面に表示されたら、Frameで操作してください。

以降は同じシェルで、順に実行します。最初に、接続先を設定して接続を確かめます。

```sh
FRAME=steamos@<Frameのホスト名またはIP>
BASE=.local/share/frame-pcvr-easy
ssh "$FRAME" true && echo "SSH OK"
```

## 1. ダウンロード [必須]

[Releases](https://github.com/ji10me/SteamFrame_Standalone_PCVR_VRChat/releases)の一番上（最新）のリリースから、`SteamFrame-PCVR-VRChat-Setup-Windows-alpha.zip`を`frame-setup`フォルダーへダウンロードします。ブラウザーでも、リンクをコピーして`curl -fLO <リンク>`でもかまいません。

```sh
mkdir -p frame-setup && cd frame-setup
# ここへ SteamFrame-PCVR-VRChat-Setup-Windows-alpha.zip を置く
```

**[任意] ZIPの確認:** 表示された値が、リリースのページでこのファイルの横に表示されている`sha256:`の値と同じか、目で比べます。違えば先へ進まないでください。

```sh
sha256sum SteamFrame-PCVR-VRChat-Setup-Windows-alpha.zip
```

展開します。`setup/LICENSE.txt`に、利用許諾と無保証の説明があります。導入前に読んでください。

```sh
unzip -o SteamFrame-PCVR-VRChat-Setup-Windows-alpha.zip -d setup
```

## 2. 導入パッケージの取り出し [必須]

Frameへ送るのは、`FrameSetup.exe`の中にリソースとして入っているZIP（payload）です。`7z`で取り出します。

```sh
7z e -tPE -so setup/FrameSetup.exe .rsrc/RCDATA/101 > frame-payload.zip
```

payloadはEXEの一部なので、手順1でZIPを確認していれば、payloadも確認済みです。

## 3. Frameへ送って展開する [必須]

自分だけが読める（権限0700）フォルダーを作り、そこへ送って展開します。

```sh
ssh "$FRAME" "umask 077; mkdir -p $BASE/staging && cat > $BASE/staging/frame-payload.zip" < frame-payload.zip
ssh "$FRAME" "umask 077; cd $BASE/staging && mkdir kit && unzip -q frame-payload.zip -d kit && rm frame-payload.zip"
```

`mkdir kit`が「File exists」で失敗したら、前回の展開が残っています。手順6の削除を実行してから、やり直してください。

## 4. 事前検査 [任意]

読み取り専用です。何も変更しません。

```sh
ssh "$FRAME" "python3 -B $BASE/staging/kit/frame_setup.py check"
```

1行のJSONが表示されます。`"ready": true`なら、そのまま導入できます。`false`のときは`"errors"`に理由が日本語で出ます（終了コードは`ready`に関係なく0です）。

- 「VRChatを完全に終了してから…」: VRChatを終了してください。
- 「Steamを起動し、開発者モードを有効にしてください」: 「用意するもの」を確認してください。
- 「Steamで先にインストールしてください: VRChat」「…の導入を確認できません」「…の構成を確認できません」: `install`が、不足する部品とPCVR版VRChatをSteamから取得します。この段階では出ても問題ありません。
- `"warnings"`にProtonの版違いが出ても、導入は止まりません。

## 5. インストール [必須]

`setup/LICENSE.txt`を読んで同意できるなら、`--accept-alpha-license`を付けて実行します。EXEの同意チェックと同じ意味です。

```sh
ssh -o ServerAliveInterval=15 "$FRAME" "python3 -B $BASE/staging/kit/frame_setup.py install --accept-alpha-license"; echo "exit=$?"
```

進捗が1行ずつ表示されます。Steamからの取得を待つため、時間がかかります。`exit=0`で`installed`と表示されれば完了です。

`exit=2`で止まったときは、表示された理由を確認します。導入済みなら、そのままで問題ありません。途中で失敗した場合は、次に`install`を実行すると「前回の導入が未完了です」と表示されます。原因を取り除き、手順7の`uninstall`で片付けてから、もう一度`install`を実行してください。

### Android版VRChatが入っていたら

`exit=42`と`android-present`で止まります。この時点では何も削除していません。

Android版を削除すると、ローカルの設定やデータを失うことがあります。必要なデータを保管し、削除してよいときだけ、`--uninstall-android-first`を付けて実行し直してください。EXEの警告で「はい」を選ぶのと同じです。自分でSteamから削除してから、上のコマンドを実行し直してもかまいません。

```sh
ssh -o ServerAliveInterval=15 "$FRAME" "python3 -B $BASE/staging/kit/frame_setup.py install --accept-alpha-license --uninstall-android-first"
```

### 8GiBの補助スワップ [任意]

メモリー不足への備えです。`install`には含まれないため、導入後に次を実行します。ext4と28GiB以上の空きが必要で、有効化には`sudo`のパスワードを使います。有効になるのはFrameを再起動するまでです。再起動後は、2つ目のコマンドだけをやり直します。

```sh
ssh "$FRAME" "python3 -B $BASE/swap_admin.py prepare"
ssh -t "$FRAME" "cmp $BASE/staging/kit/swap_setup.py $BASE/swap_admin.py && sudo /usr/bin/python3 -I $BASE/swap_admin.py enable"
```

`cmp`は、管理者権限で動かすファイルが、パッケージに入っているものと同じことを確かめます。再起動後にやり直すときは、手順3でパッケージを送り直してください。

## 6. 後片付け [おすすめ]

展開したファイルは、導入が終われば不要です。Frameから削除します。

```sh
ssh "$FRAME" "rm -rf $BASE/staging/kit"
```

PC側の`frame-setup`フォルダーは、アンインストールにも使うので残しておいてください。

## 7. アンインストール [必要なとき]

VRChatを完全に終了してから、手順3でパッケージをもう一度送って展開し、次を実行します。新しいシェルでは、先頭の`FRAME`と`BASE`を設定し直し、`frame-setup`フォルダーで手順3を実行してください。

```sh
ssh "$FRAME" "python3 -B $BASE/staging/kit/frame_setup.py uninstall"; echo "exit=$?"
```

`exit=43`は、導入時に作った補助スワップが有効なので、先に解除が必要という意味です。解除してから、もう一度`uninstall`を実行します。

```sh
ssh -t "$FRAME" "cmp $BASE/staging/kit/swap_setup.py $BASE/swap_admin.py && sudo /usr/bin/python3 -I $BASE/swap_admin.py disable"
```

起動設定は元に戻り、専用の実行環境は削除されます。ログイン情報を含む自分のPrefixは、Frameの`~/.local/share/frame-pcvr-easy/retained/`に残り、自動では削除されません。もう一度インストールすると新しいPrefixになるので、VRChatへのログインはやり直しになります。Steamで入れたゲーム本体と共有の互換ツールも残ります。終わったら、手順6で展開したファイルを削除してください。

## 導入後

FrameのSteamからVRChatをVRモードで起動します。VRChat内のグラフィック設定は、アンチエイリアスをOFF、そのほかをすべてLOWにしてください。詳しくは[インストール説明書](../installer/README.ja.md)を参照してください。
