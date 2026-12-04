# 性能A/B試験

FEXビルド、DXVK、`mf.dll`、GStreamerプラグイン、またはキット全体の候補が、導入済みのものより速いかをFrame実機で比べるための手順です。
英語版: [PERFORMANCE_TESTING.en.md](PERFORMANCE_TESTING.en.md)

導入済みのリリースが基準(`baseline`)です。候補は計測の間だけリリースへ差し替えられ、終了時に元へバイト単位で戻ります。
計測はビルドを交互に(ラウンドごとに順序を回転して)繰り返し、温度が下がるのを待ち、結果はPRへ貼れる表にまとめます。

道具は `tools/perf_ab*.py` と `tools/fex_microbench.c` です。実機で、`steamos` としてSSHで動かします(Python 3.9以上)。

## 始める前に

* SteamVRが動いていて、ヘッドセットのロックが解除されていること。再起動後やスリープからの復帰後はPINのロック画面になっていて、その状態でもVRChatは起動しますが、数値は正しくありません。
* `ingame` の開始時と各窓の計測中は、ヘッドセットを装着するか、着用検知センサーを布で覆うこと。センサーを開けたまま(DFRなし)で測るには `--uncovered` を使います([布か、覆わないか](#布か覆わないかdfr)を参照)。計測ツールがディスプレイを点けたままにするので、窓と窓の間はヘッドセットをどこに置いても構いません。
* VRChatを終了していること。ヘッドセットでVRChatを一度起動してログインしてあること(計測用のプライベートインスタンスを作るため、ユーザーIDをVRChatのログから読みます)。

## 手順

```sh
# PCから: tools/ をヘッドセットへ置く(__pycache__ は除く)
FRAME=steamos@<Frameのホスト名またはIP>
ssh "$FRAME" 'mkdir -p ~/sfvr-perf-bench/tools'
tar -C tools --exclude=__pycache__ -cf - . | ssh "$FRAME" 'tar -C ~/sfvr-perf-bench/tools -xf -'

# ヘッドセット上で
cd ~/sfvr-perf-bench/tools
python3 perf_ab.py build-micro                    # x86-64のマイクロベンチをビルド
python3 perf_ab.py add mine --fex runtime.tar.xz  # 候補を登録
python3 perf_ab.py micro --rounds 6
python3 perf_ab.py ingame --rounds 6
python3 perf_ab.py summarize --markdown           # PRへ貼る表
```

`--work DIR`(コマンドの前に置く。または環境変数 `SFVR_PERF_BENCH`)で作業場所を変えられます。既定は `~/sfvr-perf-bench` で、`variants/`(登録した候補)、`results/`(結果)、`microbench/` を置きます。
sshが切れても、後始末(VRChatの停止と、インストールの復元)を経て終了します。sshより長く走らせるには、systemdで起動します(`systemctl --user stop sfvr-perf-ab` で同じように止まります)。

```sh
systemd-run --user --unit=sfvr-perf-ab --collect -p StandardOutput=append:$HOME/perf-ab.log -p StandardError=append:$HOME/perf-ab.log \
    python3 ~/sfvr-perf-bench/tools/perf_ab.py ingame --rounds 6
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

ラウンドごとに各ビルドを回転した順序で、VRChatを止める → 入れ替える → ワールドのプライベートインスタンスへ起動 → `Finished entering world` まで測る → 20秒待つ → 60秒を標本化(0.5秒ごとの `openvr-stats`)、を繰り返します。`vrcmark` では代わりにベンチマークの部屋C1の中で標本化します([VRCMark C1](#vrcmark-c1)を参照)。`--world`、`--region`、`--rounds`、`--variant NAME`(繰り返し可)で内容を選びます。

| 指標 | 意味 |
|---|---|
| `load_s` | 起動からワールドに入るまで |
| `frames_per_s`、`presents_per_s`、`reprojected_per_s`、`dropped_per_s` | フレーム、present、リプロジェクション、ドロップ |
| `client_interval_ms`、`scene_gpu_ms`、`compositor_gpu_ms` | `openvr-stats` の時間 |
| `cpu_ms_per_frame` | SteamがVRChatのために起動したプロセス全体のCPU時間をフレームあたりで割ったもの。FEX比較のCPU側の指標 |
| `cpu_temp_c`、`gpu_mhz` | 温度とGPUクロック(参考) |
| `gaze_valid_share` | DFRの視線ブリッジが有効な視線を持っていた(DFRが効いていた)標本の割合(参考)。記録するだけで、ランを無効にする理由にはしません |

## ワールドとプライベートインスタンス

| `--world` | 内容 |
|---|---|
| `box`(既定) | "1's Optimized Box"。軽いワールド(72 fps、シーンGPU約11 ms、`client_interval` 約4 ms、約1.5コア使用)なので、CPUの差はfpsではなく `cpu_ms_per_frame` と `load_s` に出ます。CPU・FEXの比較向き |
| `idle-home` | Idle Home。GPU律速(シーンGPU約27 ms)で、フレームレートがCPUの差を隠すため、GPU側の変更の基準用。ワールドのProTVプレーヤーが読み込みの約12秒後にYouTube動画を自動で再生するので、窓には動画のデコードも含まれます: `--mf`・`--gst` の候補にはこのワールドを使います。動画が再生されたかはVRChatのログで分かります(`[Video Playback] ... resolved` のあと `Now Playing`)。URLが解決できなかったランには動画がありません |
| `vrcmark` | VRCMark v3の部屋C1だけ。複数コアでPhysBonesを模擬し(約11 fps、約3.7コア使用)、プリセットで最も重いCPU負荷で、センサーを覆っても開けても同じ結果です。ランごとに人がC1を押します |
| `wrld_...` | 任意のワールドID |

ランごとに、自分専用の招待制インスタンス `wrld_...:sfvr<乱数>~private(<自分のID>)~region(jp)`(`--region us|use|eu|jp`、既定は `jp`)を新しく作ります。他の人はいないので、計測中に他人のアバターが読み込まれることはありません。設定する項目はありません。

* 起動は `steam -ifrunning -applaunch 438100 "vrchat://launch?ref=sfvr-perf-ab&id=<場所>"` で、VRモードのまま起動します。
* ユーザーIDは以前のVRChatのログ("post login checks" の行)から読みます。表示も保存もせず、結果にはワールドID・インスタンス名・リージョンだけが残ります。
* 入室のたびに、ログの `Joining` の行が、要求したワールド・インスタンスと `~private(<自分>)` であることを確認し、違えば中止します(`wrong-instance`、`instance-not-private`)。窓が終わるまでに他のプレイヤーの `OnPlayerJoined` が出ても中止します(`other-player`)。
* この起動ではVRChatが `Failed creating world instance ...: Bad response data` を記録しますが、そのままインスタンスに入るので問題ありません。クライアントが作った `~nonce(...)` を付けるとVRChatは拒否してエラーワールドへ行くため、付けません。

### VRCMark C1

VRCMarkは部屋をフレーム数(60 × 平均fps)で採点します。10.97 fpsのC1は662点で、同じ60秒に計測ツールが数えたフレームは658でした。そのため計測ツールはC1を自分のカウンターで測り、VRCMarkの結果写真は読みません。使うのはC1だけです: C2はFrameではGPU律速で、G1とG2は9〜18 fpsで `idle-home` と重なります。

1. `ingame --world vrcmark`(または `--uncovered` 付き)を起動し、ヘッドセットを装着します。
2. 計測ツールが `press C1` と表示したら、VRCMarkの部屋の開始ボタンC1を押します(Run Allではありません)。
3. ヘッドセットを外し、センサーを覆います(`--uncovered` のときは開けたままにします)。

フレームレートが5秒続けて25 fps未満になったときに部屋が始まったとみなすので、スポーン直後の短い引っかかりを部屋と取り違えません。窓は部屋の開始から25秒後(ヘッドセットを外す時間)に始まり、33秒続き、部屋の60秒の中に収まります。600秒以内に誰もC1を押さなかったラン(`no-room`)と、窓の終わりにフレームレートが25 fps以上に戻っていたラン(`room-ended`)は無効です。ランごとに手順2〜3を繰り返します。

## 無効な計測

| 罠 | ツールの対処 |
|---|---|
| デスクトップモード(`Could not initialize OpenVR`、vrserver・vrcompositor・gamescope-wlの消失や再起動) | 中止します。以後の起動もデスクトップモードのままになり、再起動が必要なことがあります |
| ロック画面(再起動後やスリープ復帰後のPIN) | VRChatは起動して `scene_app_is_vrchat` もtrueですが、数値が狂います(`client_interval_ms` が通常の10〜15 msではなく約48 ms)。開始前・各ランの前・各窓の後に、Steamのループバックのデバッグポート経由で `IsLockScreenActive()` を尋ね、trueなら中止します(実機で確認済み: PIN画面でtrue、解除後はfalse)。ロック画面の判定はこれだけなので、値を読めない場合も中止します。フレーム時間では判定しません: VRCMark C1のような重いワールドは、もともと1フレームに約80 msかかります |
| 着用検知(IR) | `hmd_activity` が1、姿勢が有効、トラッキングが正常のときだけ着用扱い(センサーを覆っていれば着用扱い)。窓の大半が着用でなければ無効(`not-worn`)。窓の外では着用状態は関係なく、待つこともありません。画面オフの時間を延ばしていなければ、覆わないと約4.7秒でスタンバイに入ります。`--uncovered` では逆で、`hmd_activity` が0でなければならず、窓の大半が覆われていない状態でなければ無効(`covered`)です |
| 熱 | 毎回70 °C以下まで待ち、順序は回転します |
| その他 | 読み込みタイムアウト(240 s)、クラッシュ、ダッシュボード表示、VRChatがシーンにいない、カウンターの巻き戻り、5 fps未満、C1が始まらない・窓の終わりまでに終わった: そのランだけ無効。無効が3回続くと中止します |

消えたディスプレイには何も描画されないため、`ingame` は実行中ずっと `power.turnOffScreensTimeout` を86400にして(SteamVRの `vrcmd` 経由)、終了時に元へ戻します(既定値を書き戻すと `steamvr.vrsettings` からキーが消え、Frameではファイルが変更前とバイト単位で同一でした)。延ばした時間は点いているディスプレイを点けたままにしますが、スタンバイ中のヘッドセットは起こさないので、延ばしたあと最大120秒、1回の着用(装着か覆い)を待ち、なければ `not-worn` で中止します。ディスプレイが点いた状態でセンサーを約38秒開けたbox世界では描画に変化がなかった(`hmd_activity` が0になっただけ)ものの、`--uncovered` で計測しない限り、その窓は `not-worn` として無効です。

### 布か、覆わないか(DFR)

SFVRは視線追跡による中心窩レンダリング(DFR)で描画します。有効な視線があればDXVKは視線の周りだけを最高の細かさで描き、なければ全体を最高の細かさで描きます。Valveの視線追跡はセンサーが覆われていれば布の下でも有効な視線を返すので、布で覆うと実際のプレイと同じくDFRが効きます。Frameでの実測(各1回):

| 部屋 | 覆う(布) | 覆わない |
|---|---|---|
| VRCMark G1(GPU律速) | 17.7 fps、シーンGPU 55.8 ms、視線有効97 % | 14.9 fps、シーンGPU 67.1 ms、視線有効3 % |
| VRCMark C1(CPU律速) | 10.97 fps、3.67コア | 10.97 fps、3.68コア |

* 覆う: DFRは効きますが、視線は布の下で追跡が目を見つけた位置になります。ほぼ一点に留まるものの動くことがあり、GPU律速の場面ではランごとにばらつくことがあります。
* `--uncovered`: 全体を最高の細かさで描くので、確実に安定した基準になりますが、GPU律速の場面は実際のプレイより遅くなります。窓が始まる前に、センサーを開けたままヘッドセットを置いてください。

CPU・FEXの比較では、C1でも、どちらでも72 fpsで描画する `box` でも違いはありませんでした。どちらで測ったランかは `gaze_valid_share` で分かり、`meta.json` にもモード(`sensor`)が残ります。

## 安全性

* 入れ替え前にVRChatが動いていないことと、導入済みファイルが `runtime.json` と一致することを確認します。満たさなければ何も変更せず終了します(終了コード2)。
* 元のファイルと `runtime.json` は `<release>/work/perf-ab/` に保存されます。`restore` は全ファイルと `runtime.json` を(更新時刻も含め)バイト単位で元に戻します。差し替えのたびに `runtime.json` のハッシュを書き換えるので、`launch.py` の完全性検査は通ります。
* `micro` と `ingame` は必ず `finally` で元へ戻します。強制終了したあとは `python3 perf_ab.py restore`(電源設定も戻します)。`status` で状態を確認できます。
* 入れ替え時に止めるのはこのリリースのFEXServerだけで、PIDを指定して止めます。インストーラーのロックを尊重し、同時に走る計測は1つだけです。

### VRChatの止め方

`TerminateApp("438100", false)`(Steamのデバッグポート経由)で、Steamの停止ボタンと同じです。より穏やかな方法は見つかりませんでした: `TerminateApp` の2通りもSIGTERMも、約0.6秒で猶予なくVRChatを終了させ、VRセッションには影響しませんでした。過去に1回、停止の約5秒後にgamescopeがSIGABRTで落ちました(`wlr_seat_keyboard_notify_enter: Assertion 'surface' failed`)。ヘッドセットはセンサーを覆ったまま長く放置されていて、原因は分かっていません。
そのため、停止のたびに15秒間vrserver・vrcompositor・gamescope-wlのPIDを監視し、変化したら中止します。

## 結果の読み方

`summarize`(または `--markdown`)は、指標ごとに中央値と範囲、基準に対する変化(中央値の変化%、ラウンド毎の変化の中央値、候補が良かったラウンド数、符号検定のp値)、基準側のばらつき(`base spread %`、これがノイズの目安)を表示します。無効ランは理由つきで別に列挙され、中央値には入りません。ラウンドが6未満、無効ランで数が揃わない、中止された、といった場合は注記が付きます。
差が `base spread %` 以内なら、差とは言えません。p ≤ 0.05 に届くのは6ラウンド以上です(6ラウンドすべてで候補が良ければ p = 0.031)。それ未満の結果は目安として読んでください。

## 既知の限界

* 差し替えを実機で確認したのはFEXのファイルです。DXVK・`mf.dll`・GStreamerの差し替えはユニットテストだけで確認しています。
* 実機は1台です。熱とCPUクロックの影響は完全には消せないので、複数ラウンドで比べてください。
* VRCMarkでは、ランごとに人がC1を押す必要があります。
