# Drawing Log

Bluesky の公開投稿（お絵描き練習スレッド）を自動取得し、Hugo で静的サイト化して GitHub Pages に公開する個人用・追記型アーカイブサイトです。

## 特徴

- Bluesky 公開 API（認証不要）から対象タグ付きルート投稿とそのスレッドを取得
- 画像を JPEG（`quality: 85`、透過は白背景合成）でローカル保存
- 追記型マージ（Bluesky 側で編集・削除されても過去アーカイブを保持）
- Hugo による静的サイト生成（一覧・詳細・タグ絞り込み・ライトボックス拡大表示）
- GitHub Actions による定期同期・自動デプロイ

## セットアップ

```bash
pip install -r requirements.txt
```

## ローカルでの取得・プレビュー手順

1. **Bluesky から取得して Hugo 用記事を生成**

```bash
BSKY_ACTOR="あなたのハンドル.bsky.social" \
BSKY_TARGET_TAG="おえかききろく" \
BSKY_TAG_BLACKLIST="おえかききろく" \
./scripts/sync_and_generate.sh
```

2. **Hugo でローカルプレビュー**（Hugo がインストールされている場合）

```bash
hugo server
```

ブラウザで `http://localhost:1313` を開いて確認できます。

### 検証データの削除（初期化）

ローカル検証で生成した記事・画像・アーカイブデータをリセットする場合：

```bash
rm -rf content/threads/* assets/images/*
cat <<'EOF' > data/archive.json
{
  "meta": {
    "schemaVersion": 1,
    "actor": "",
    "lastSyncedAt": null
  },
  "threads": []
}
EOF
```

## GitHub Actions / GitHub Pages 設定

1. リポジトリの **Settings > Pages > Source** を **GitHub Actions** に設定します。
2. **Settings > Secrets and variables > Actions** に以下の Secrets を登録します：
   - `BSKY_ACTOR`: Bluesky のハンドルまたは DID（例: `hogehoge.bsky.social`）
   - `BSKY_TARGET_TAG`: 取得対象タグ（例: `おえかききろく`）
   - `BSKY_TAG_BLACKLIST`: 記事のタグ一覧から除外するタグ（カンマ区切り、例: `BSKY_TAG_BLACKLIST=おえかききろく,タグ2,タグ3`）

## カスタマイズ

- **サイトタイトル・タイムゾーン**: `hugo.toml`
- **デザイン（色・余白・レイアウト）**: `static/css/styles.css`、`layouts/`
