# 性能A/B試験

FEXビルド、DXVK、`mf.dll`、GStreamerプラグイン、またはキット全体の候補が、導入済みのものより速いかをFrame実機で比べるための手順です。
英語版: [PERFORMANCE_TESTING.en.md](PERFORMANCE_TESTING.en.md)

導入済みのリリースが基準(`baseline`)です。候補は計測の間だけリリースへ差し替えられ、終了時に元へバイト単位で戻ります。
計測はビルドを交互に(ラウンドごとに順序を回転して)繰り返し、温度が下がるのを待ち、結果はPRへ貼れる表にまとめます。

道具は `tools/perf_ab*.py` と `tools/fex_microbench.c` です。実機(`ssh frame`、Python 3.9以上)で動かします。

## 始める前に

* SteamVRが動いていて、ヘッドセットのロックが解除されていること。再起動後はPINのロック画面になっていて、その状態でもVRChatは起動しますが、数値は正しくありません。
* ヘッドセットを装着するか、着用検知センサーを布で覆うこと。装着していない・覆っていない状態では数秒でスタンバイに入ります。
* VRChatを終了していること。ヘッドセットでVRChatを一度起動してログインしてあること(計測用のプライベートインスタンスを作るため、ユーザーIDをVRChatのログから読みます)。

## 手順

```sh
# PCから: tools/ をヘッドセットへ置く(__pycache__ は除く)
ssh frame 'mkdir -p ~/sfvr-perf-bench/tools'
tar -C tools --exclude=__pycache__ -cf - . | ssh frame 'tar -C ~/sfvr-perf-bench/tools -xf -'

# ヘッドセット上で
cd ~/sfvr-perf-bench/tools
python3 perf_ab.py build-micro                    # x86-64のマイクロベンチをビルド
python3 perf_ab.py add mine --fex runtime.tar.xz  # 候補を登録
python3 perf_ab.py micro --rounds 5
python3 perf_ab.py ingame --rounds 5 --keep-displays-on
python3 perf_ab.py summarize --markdown           # PRへ貼る表
```

`--work DIR`(コマンドの前に置く。または環境変数 `SFVR_PERF_BENCH`)で作業場所を変えられます。既定は `~/sfvr-perf-bench` で、`variants/`(登録した候補)、`results/`(結果)、`microbench/` を置きます。
sshが切れても、後始末(VRChatの停止と、インストールの復元)を経て終了します。sshより長く走らせるには、systemdで起動します(`systemctl --user stop sfvr-perf-ab` で同じように止まります)。

```sh
systemd-run --user --unit=sfvr-perf-ab --collect -p StandardOutput=append:$HOME/perf-ab.log -p StandardError=append:$HOME/perf-ab.log \
    python3 ~/sfvr-perf-bench/tools/perf_ab.py ingame --rounds 5 --keep-displays-on
```

### 候補の登録(`add NAME ...`)

| 指定 | 入れ替わるもの |
|---|---|
| `--fex PATH` | FEXの8ファイル: `runtime.tar.xz`、展開したもの、またはリリースの `runtime/` ディレクトリ |
| `--dxvk PATH...` | `d3d11.dll` と `dxgi.dll`(ディレクトリ、または2ファイル) |
| `--mf PATH` | `mf.dll` |
| `--gst PATH` | `libgstvideo4linux2.so` |
| `--kit PATH` | `frame-payload.zip` または展開したキット: 含まれる部品すべて |

差し替えできるのは `runtime.json` が既に載せているファイルだけで、FEXとDXVKは組で入れ替えます。候補の中身はそれ以上検証しません(試す対象は既に信頼しているビルドのはずです)。各ファイルのsha256は結果に記録され、表が何を測ったかが分かります。
`--replace` で同名の候補を上書きします(消すには `variants/` の下のディレクトリを削除)。`apply NAME` は `restore` まで候補を手動でリリースへ入れ、`status` は適用状態と登録済みの候補を表示します。

### マイクロベンチ(`micro`)

`tools/fex_microbench.c` はlibcなしの静的x86-64プログラムです(バイナリはコミットしません)。

* `syscall N` — `getppid` をN回。FEXのsyscall変換。
* `jit N` — 異なる関数をN個書き出してから、それぞれを1回ずつ呼びます。FEXのコンパイラーに負荷がかかり、ワールド読み込みに近い動きです。
* `compute N` — 4 MiBの配列に対する整数ハッシュ。変換済みコードの質。

ヘッドセットにはx86-64のgccがないので、`build-micro` はclangと`ld.lld`(どちらもFrameにあります)でクロスコンパイルします。x86-64のgccがあればそれも使えます。実際のコマンドは表示されます。

各FEXビルドを `taskset` でCPU 6(A720)とCPU 7(X4)に固定し、ラウンドごとに順序を回転して走らせます(`--cpus` で変更可)。ビルドごとに専用のFEX設定と作業場所を使い、実行前に70 °C以下まで待ちます。
SteamVRはvrcompositorとvrserverをCPU 0〜4に置き、VRChatを止めていてもCPU 3〜5では他のプロセスが10〜16 %を使っていました。静かなのはCPU 6と7です。ただしCPU 6も常に静かとは限らず(他のプロセスが11〜14 %使うことがあり、CPU 7では2 %でした)、CPU 6の実行が多く除外されるときはラウンドを増やすか `--cpus 7` にしてください。
出力のチェック値が既知の答えと違う実行は `wrong-result`、計測中に他のプロセスが固定したコアを10 %を超えて使った実行は `busy-core` で無効になります。

### VR内(`ingame`)

ラウンドごとに各ビルドを回転した順序で、VRChatを止める → 入れ替える → ワールドのプライベートインスタンスへ起動 → `Finished entering world` まで測る → 20秒待つ → 60秒を標本化(0.5秒ごとの `openvr-stats`)、を繰り返します。`--world`、`--region`、`--rounds`、`--variant NAME`(繰り返し可)で内容を選びます。

| 指標 | 意味 |
|---|---|
| `load_s` | 起動からワールドに入るまで |
| `frames_per_s`、`presents_per_s`、`reprojected_per_s`、`dropped_per_s` | フレーム、present、リプロジェクション、ドロップ |
| `client_interval_ms`、`scene_gpu_ms`、`compositor_gpu_ms` | `openvr-stats` の時間 |
| `cpu_ms_per_frame` | SteamがVRChatのために起動したプロセス全体のCPU時間をフレームあたりで割ったもの。FEX比較のCPU側の指標 |
| `cpu_temp_c`、`gpu_mhz` | 温度とGPUクロック(参考) |

## ワールドとプライベートインスタンス

| `--world` | 内容 |
|---|---|
| `box`(既定) | "1's Optimized Box"。軽いワールド(72 fps、シーンGPU約11 ms、`client_interval` 約4 ms、約1.5コア使用)なので、CPUの差はfpsではなく `cpu_ms_per_frame` と `load_s` に出ます。CPU・FEXの比較向き |
| `idle-home` | Idle Home。GPU律速(シーンGPU約27 ms)で、フレームレートがCPUの差を隠すため、GPU側の変更の基準用 |
| `vrcmark` | VRCMark v3。ワールド内で人が計測を開始します。ツールは読み込みだけを測ります |
| `wrld_...` | 任意のワールドID |

ランごとに、自分専用の招待制インスタンス `wrld_...:sfvr<乱数>~private(<自分のID>)~region(eu)`(`--region us|use|eu|jp`)を新しく作ります。他の人はいないので、計測中に他人のアバターが読み込まれることはありません。設定する項目はありません。

* 起動は `steam -ifrunning -applaunch 438100 "vrchat://launch?ref=sfvr-perf-ab&id=<場所>"` で、VRモードのまま起動します。
* ユーザーIDは以前のVRChatのログ("post login checks" の行)から読みます。表示も保存もせず、結果にはワールドID・インスタンス名・リージョンだけが残ります。
* 入室のたびに、ログの `Joining` の行が、要求したワールド・インスタンスと `~private(<自分>)` であることを確認し、違えば中止します(`wrong-instance`、`instance-not-private`)。窓が終わるまでに他のプレイヤーの `OnPlayerJoined` が出ても中止します(`other-player`)。
* この起動ではVRChatが `Failed creating world instance ...: Bad response data` を記録しますが、そのままインスタンスに入るので問題ありません。クライアントが作った `~nonce(...)` を付けるとVRChatは拒否してエラーワールドへ行くため、付けません。

## 無効な計測

| 罠 | ツールの対処 |
|---|---|
| デスクトップモード(`Could not initialize OpenVR`、vrserver・vrcompositor・gamescope-wlの消失や再起動) | 中止します。以後の起動もデスクトップモードのままになり、再起動が必要なことがあります |
| ロック画面(再起動後のPIN) | VRChatは起動して `scene_app_is_vrchat` もtrueですが、`client_interval_ms` が約48 ms(通常10〜15 ms)になります。Steamの `IsLockScreenActive()` を尋ねて中止します。窓の `client_interval_ms` の中央値が40 msを超えるランも無効です |
| 着用検知(IR) | `hmd_activity` が1、姿勢が有効、トラッキングが正常のときだけ着用扱い(センサーを覆っていれば着用扱い)。そうでなければ開始を拒否し、窓の大半が着用でなければ無効(`not-worn`)。覆わないと約4.7秒でスタンバイに入ります |
| 熱 | 毎回70 °C以下まで待ち、順序は回転します |
| その他 | 読み込みタイムアウト(240 s)、クラッシュ、ダッシュボード表示、VRChatがシーンにいない、カウンターの巻き戻り、5 fps未満: そのランだけ無効。無効が3回続くと中止します |

`--keep-displays-on` は、ラン中だけ `power.turnOffScreensTimeout` を86400にして(SteamVRの `vrcmd` 経由)、センサーが開いてもディスプレイが消えないようにし、終了時に元へ戻します(既定値を書き戻すと `steamvr.vrsettings` からキーが消え、Frameではファイルが変更前とバイト単位で同一でした)。この設定でセンサーを約38秒開けたbox世界では描画に変化がなかった(`hmd_activity` が0になっただけ)ものの、その窓は `not-worn` として無効です。

## 安全性

* 入れ替え前にVRChatが動いていないことと、導入済みファイルが `runtime.json` と一致することを確認します。満たさなければ何も変更せず終了します(終了コード2)。
* 元のファイルと `runtime.json` は `<release>/work/perf-ab/` に保存されます。`restore` は全ファイルと `runtime.json` を(更新時刻も含め)バイト単位で元に戻します。差し替えのたびに `runtime.json` のハッシュを書き換えるので、`launch.py` の完全性検査は通ります。
* `micro` と `ingame` は必ず `finally` で元へ戻します。強制終了したあとは `python3 perf_ab.py restore`(電源設定も戻します)。`status` で状態を確認できます。
* 入れ替え時に止めるのはこのリリースのFEXServerだけで、PIDを指定して止めます。インストーラーのロックを尊重し、同時に走る計測は1つだけです。

### VRChatの止め方

`TerminateApp("438100", false)`(Steamのデバッグポート経由)で、Steamの停止ボタンと同じです。より穏やかな方法は見つかりませんでした: `TerminateApp` の2通りもSIGTERMも、約0.6秒で猶予なくVRChatを終了させ、VRセッションには影響しませんでした。過去に1回、停止の約5秒後にgamescopeがSIGABRTで落ちました(`wlr_seat_keyboard_notify_enter: Assertion 'surface' failed`)。着用検知のスタンバイ出入りの最中で、停止方法ではなくフォーカス競合と見ています。
そのため、停止・起動の前に着用状態が10秒以上安定するのを待ち、停止後15秒はvrserver・vrcompositor・gamescope-wlのPIDを監視し、変化したら中止します。計測中にヘッドセットが外された場合はVRChatを強制終了せず、自分で止めて `restore` するよう案内します。

## 結果の読み方

`summarize`(または `--markdown`)は、指標ごとに中央値と範囲、基準に対する変化(中央値の変化%、ラウンド毎の変化の中央値、候補が良かったラウンド数、符号検定のp値)、基準側のばらつき(`base spread %`、これがノイズの目安)を表示します。無効ランは理由つきで別に列挙され、中央値には入りません。ラウンドが6未満、無効ランで数が揃わない、中止された、といった場合は注記が付きます。
差が `base spread %` 以内なら、差とは言えません。

## 既知の限界

* PINロック画面の検出(`IsLockScreenActive()`)は実機の本物のロック画面では未検証です(それ以外では false)。`client_interval_ms` の確認が第二の防御です。
* 差し替えを実機で確認したのはFEXのファイルです。DXVK・`mf.dll`・GStreamerの差し替えはユニットテストだけで確認しています。
* `eu` 以外のリージョンのプライベートインスタンスは試していません。
* 実機は1台です。熱とCPUクロックの影響は完全には消せないので、複数ラウンドで比べてください。
