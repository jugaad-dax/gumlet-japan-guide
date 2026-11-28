# 2026-11-28 料金比較の参照ソース

- Gumlet公式料金: https://www.gumlet.com/pricing/
  - Creator: 年払い $6/月、1,000 storage mins、3,000 GB/月
  - Growth: 年払い $19/月、3,000 storage mins、3,000 GB/月
  - Business: 年払い $99/月、15,000 storage mins、3,000 GB/月
  - DRM add-on: $99/月、100,000 views/月込み、追加は$1/1,000 views
  - Dynamic Watermark: Businessに掲載
  - Streaming overage: Creator/Growth $0.10/GB、Business $0.06/GB
- Gumlet 2026 pricing update: https://www.gumlet.com/blog/gumlet-pricing-update-2026/
  - DRMをBusinessから分離し、必要な場合だけ$99/月。公式記事内で旧価格と年払い価格を説明。
- Cloudflare Stream公式料金: https://developers.cloudflare.com/stream/pricing/
  - Storage: $5/月 per 1,000 minutes capacity
  - Delivery: $1 per 1,000 minutes delivered
  - Ingress/encoding無料、bandwidth/egressはdeliveryに含まれる
- AWS MediaConvert公式料金: https://aws.amazon.com/mediaconvert/pricing/
  - 出力分数×解像度・codec等のnormalized minutesで課金。Professional tierは出力条件で倍率が変わるため、厳密な見積もりには設定確認が必要。
- AWS CloudFront公式料金: https://aws.amazon.com/cloudfront/pricing/
  - 固定料金プランと従量課金を選択できる。AWS自前構築の比較ではCloudFrontだけでなくMediaConvert、S3、監視等を含む旨を明記する。

想定モデルケース: 動画100本、月間1TB配信、月間視聴10万分。各社の課金単位が異なるため、概算値であり、税・地域・契約条件・エンコード設定・保存時間は除外する。Gumletの1TBは3,000GB枠内、Cloudflare Streamのdeliveryは100,000分=$100、storageは動画総時間次第で別計算。AWSはリージョンと出力条件で変動するため単一価格ではなく、算定要素を表示する。
