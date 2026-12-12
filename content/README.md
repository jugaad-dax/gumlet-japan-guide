# 共通コンテンツの更新方法

`node scripts/sync-content.mjs --write` は、現在の各HTMLを読み、共通ブロックとページメタデータだけを更新します。本文全体を過去のテンプレートへ戻しません。`node scripts/sync-content.mjs --check` は書き込みをせず、同期差分がある場合に終了コード1を返します。

| 出力 | 更新元 |
| --- | --- |
| title、description、OG/Twitter、ページJSON-LD | `content/site-data.json` と現在の可視H1 |
| 公開日・更新日 | `content/site-data.json`、既存のページJSON-LD、既存sitemapの更新日 |
| 通常FAQの可視回答とFAQPage.mainEntity | `content/site-data.json` の各ページの `faqs` |
| 13ページのFooterと会社・連絡先・privacy・termsリンク | `components/footer.html` と `content/site-data.json` の `links` |
| 可視料金表・紹介割引の参考表・料金ページのSoftwareApplication.offers.price | `pricing-data.js` の `globalThis.GumletPricing.data.plans` |
| 料金・Vimeo代替・Cloudflare/AWS比較記事の共通比較枠 | `content/comparison-method.json` |
| Vimeo移行の2ページにある仕様マーカー内 | `content/vimeo-import.json` と `scripts/render-vimeo-import.mjs` |

FAQは通常の可視質問だけをデータに登録します。`structured: true` の質問を既存の通常FAQPageへ出力します。ホームは通常FAQ10問のうち既存の8問を構造化する対応を維持しています。AI自動生成の追加3問は別ブロックとして保持します。埋め込みガイドの3問は既存の見出しと本文の形式を保ちます。

Footerのブランドと紹介CTAは毎回、現在のHTMLからrawで取得します。各ページの `footerBrand` と `footerCTAraw` は保存した補助値です。紹介リンクの `<a>` 全体、付随バッジ、Footer外の長いPR表示を置換対象にしません。条件確認の案内は共通Footerの隣接注記へ出力します。

著者・監修者・founder・Person・publisherなどのJSON値は再シリアライズしません。ページ単位のメタデータ、日付、通常FAQ配列、対象の料金だけをJSONの値の位置で置換します。H1は変更せず、headlineへ可視文字列をJSONエスケープして反映します。guide一覧に公開日は追加しません。

料金・代替・3つの詳細ガイドの日付はH1直後の `p.page-dates.small-note` に出力します。既存の署名入り日付表示はtimeだけを更新します。料金確認日と比較資料の確認日は記事更新日と分けます。比較記事は共通比較枠の追加に伴い2026-12-13へ更新し、その他の4記事は既存の日付を維持します。

## 既存AI更新との併用

`AI-SEO-AUTO-START/END` と `AI-SEO-AUTO-SCHEMA-START/END` の内容は全バイト保持します。既存optimizerはそのブロックと対象URLのsitemap lastmodだけを更新します。その後の `--check` は新しいlastmodを受け入れ、可視日付と既存ページJSON-LDはコンテンツ側の日付で検証するため、optimizerの対象外変更を要求しません。

明示的な `--write` ではデータ・既存ページJSON-LD・sitemapのうち最新の日付を可視表示とページJSON-LDへ反映します。AI自動更新後にページの日付も進める場合は、optimizerの差分検証を終えた後に実行してください。`--check` 自体は日付を含めて一切書き込みません。

`scripts/build.mjs` は同じ `renderSitePage` を使い、13ページの `dist` 出力だけを生成します。未来のAI更新でsitemapの日付が進んだ場合も、ソースHTMLを変更せず、配信用HTMLの日付とJSON-LDを同じ日付へ進めます。AIマーカーがない通常ページは `--check` でもsitemapとの日付整合を厳格に確認します。

可視プラン料金・保存分数・配信GB・超過単価と紹介割引の参考表は `scripts/render-pricing.mjs` でも同じ既存 `pricing-data.js` を使用します。紹介割引は条件付きの参考試算を維持します。
