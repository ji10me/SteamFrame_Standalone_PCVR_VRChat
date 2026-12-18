# 開発・再配布 / Development and redistribution

独自部分の改変・組み込み・再配布はMITの条件で可能です。
元作者の名前を含む著作権表示と、ライセンス全文を残してください。第三者部品の表示も保持してください。
本人のPrefix・認証情報・ログ・写真・視線校正値をIssue、コミット、配布物へ含めないでください。

Pythonの合成データ・モックによる試験は、リポジトリのルートで実行できます。

```sh
python3 -m unittest discover -s tests -p 'test_*.py'
```

独立したコンパイラーや外部ソースが必要な試験は、環境によりskipされます。
実機試験とWindows実機のGUI試験は別に扱ってください。
対応ソースとコンパイル手順は[再ビルド手順](installer/REBUILD.md)を参照してください。
配布バイナリは、固定した上流ソースからGitHub Actionsがビルドします。`patches/`・`scripts/release/`・`installer/`を変更すると、ブランチやプルリクエストでも同じワークフローが2回ビルドして比較します。
監査の範囲・リリースの確認方法・リリースの作り方は[監査できるリリースビルド](docs/REPRODUCIBLE_BUILDS.md)を参照してください。
FEX上流ソースには、このプロジェクトとは別の貢献規約があります。上流の規約を確認してください。

FEXビルド・DXVK・`mf.dll`・GStreamerプラグインの性能比較は、Frame実機のA/B試験キットで行えます。手順は[性能A/B試験](docs/PERFORMANCE_TESTING.md)を参照してください。
To compare the performance of a FEX build, DXVK, `mf.dll` or the GStreamer plugin on a real Frame, use the A/B kit: see [Performance A/B testing](docs/PERFORMANCE_TESTING.en.md).

Original project components may be modified, integrated and redistributed under MIT, preserving original-author copyright notices and the full license text. Third-party components retain their own licenses.
Never commit or redistribute personal prefixes, credentials, private logs, photos or gaze calibration.
Release binaries are built by GitHub Actions from pinned upstream sources; a change to `patches/`, `scripts/release/` or `installer/` runs the same workflow (two builds, compared) on your branch or pull request. What to audit, how to verify a release and how to cut one: [Auditable release builds](docs/REPRODUCIBLE_BUILDS.en.md).
