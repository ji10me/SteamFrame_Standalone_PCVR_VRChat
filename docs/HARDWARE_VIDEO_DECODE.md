# H.264動画と音声の修正

FrameのIris向けにGStreamer V4L2の出力処理を修正し、H.264のハードウェアデコードを優先します。
出力形式調整時のbuffer pool生成、drain後の再開、失敗時のエラー伝播と状態解除を対象にしています。
VP9・HEVCの未合格ハードウェア経路は有効にしません。

Wine MFには、再生速度0で開始した音声を1へ戻す際の再開修正を含めます。
対象スレッドと元のCPU割り当てが確認済み構成に一致する場合だけ、音声とJob WorkerのCPU割り当ても調整します。

ProtonのGStreamer（libavプラグイン）とwinedmoは、Steamクライアントが`ubuntu12_64/video`に置くx86_64版FFmpeg（`libavcodec.so.58`など）を使います。
FrameのSteamクライアントはARM64版のため、ARM64版のFFmpegしかありません。FEX上のx86_64版Protonはこれを読み込めず、AAC音声を含むMP4・HLS動画がすべて開けません。
インストーラーは、x86_64版Steamクライアントと同じパッケージ（`bins_codecs_steamrt64`）をValveのSteam配信元から取得します。
Steamクライアントのmanifestと照合し、確認済みのSHA256と一致する5つのライブラリーだけを専用Protonの`files/lib/x86_64-linux-gnu`へ置きます。
取得できない場合や版が異なる場合は警告して導入を続けます。その場合、AAC音声を含む動画は再生できません。

Proton's GStreamer libav plugin and winedmo use the x86_64 FFmpeg (`libavcodec.so.58` and siblings) that the Steam client provides in `ubuntu12_64/video`.
The Frame's Steam client is ARM64 and only has ARM64 copies, which x86_64 Proton under FEX cannot load, so every MP4/HLS video with AAC audio fails to open.
The installer fetches the x86_64 Steam client's own package (`bins_codecs_steamrt64`) from Valve's Steam client CDN, checks it against the client manifest, and places only the five libraries matching the tested SHA256 in the private Proton's `files/lib/x86_64-linux-gnu`.
If the download fails or the libraries changed, it warns and continues without them; videos with AAC audio then stay unplayable.

同じFrameで動画出力と、アバター読み込み中の音声改善を確認しています。
すべての動画・ワールド・長時間利用の安定性を実証したものではありません。
0.3.4再導入時は部品ハッシュを照合しましたが、動画経路の再計測は行っていません。

- [GStreamer修正とライセンス](../patches/gstreamer-iris-drain-restart/README.md)
- [Wine MF修正とライセンス](../patches/wine-mf-audio-rate-resume/README.md)
- [対応ソースと再ビルド](../installer/REBUILD.md)
- [検証範囲](VALIDATION.md)
