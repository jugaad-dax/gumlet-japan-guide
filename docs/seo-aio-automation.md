# SEO・AIO自動改善の設定と運用

この仕組みは `https://site-speedup.com/` のGSCとGA4を読み取り、改善候補を1ページ選び、Geminiによる追記をPRとして提出します。**既定はレビュー用のdraft PRで停止**します。Repository Variable `AUTO_MERGE_ENABLED` が明示的に `true` の場合だけ、全検査通過後に通常PRを作成してスカッシュマージします。生成結果を `main` へ直接pushしたり、自動レビュー承認・保護ルールの回避を行ったりしません。順位、AI検索への引用、流入増加を保証するものではありません。

実行入口は `.github/workflows/seo-aio-auto-improve.yml`、本体は `scripts/seo_aio_optimizer.py`、依存関係は `scripts/requirements.txt` です。Python 3.12とNode.js 20を使用します。設定ファイルの存在と、実データを使った本番実行の成功は別です。Secret、Google側の権限、Cloudflare連携が揃っているかは、初回の手動dry-runで確認してください。

## 実行タイミングと重複防止

定期実行は月曜・木曜の07:00 JSTです。GitHub ActionsのcronはUTCなので、`0 22 * * 0,3`、すなわち日曜・水曜の22:00 UTCを設定しています。定期実行は非dry-runです。GitHub側の混雑等で開始時刻が遅れる場合があります。

手動実行はGitHubの **Actions → SEO / AIO auto improve → Run workflow** から、必ず `main` を選択します。`dry_run` はbooleanで初期値は `true` です。別ブランチを選ぶと生成jobは実行しません。workflowは `main` に取り込まれて初めて定期実行に利用されます。

同時実行は単一の `seo-aio-optimize` concurrency groupで抑制し、実行中jobをキャンセルしません。各jobのタイムアウトは20分です。GitHubのconcurrencyはFIFOの実行予約ではなく、待機中runが入れ替わることがあります。

非dry-runでは、openな `auto-seo/` 接頭辞のPRが1件でもあれば、新たな分析・生成をスキップします。ブランチ名はJST基準の `auto-seo/YYYYMMDD` です。同日ブランチが既に存在する場合も、既存ブランチを更新せずスキップします。生成後にも両方を再確認します。pushは「リモートrefが存在しないこと」を条件にした空SHAのcreate-only leaseを使うため、確認直後に他処理が作った同日ブランチも上書きしません。

`dry_run=true` は既存PR・同日ブランチがあっても、最新mainを読み取って実APIの分析・生成・検証を実行できます。開始前に作業ツリーがcleanであることを確認し、終了後にも無変更とレポート未作成を検査します。ステージ・push・PR作成・マージはdry-runでは実行せず、既存PRやブランチの内容・状態を変更しません。concurrencyと生成時main SHA照合も維持します。

PR作成だけが失敗してブランチが残った場合は、同日再実行でそのブランチを更新しません。担当者が既存ブランチの差分を確認して手動でPRを作成するか、不要であることを確認して整理してください。レビュー待ちPRを自動更新する運用にはしていません。

## GoogleとGeminiの設定

### 読み取り専用サービスアカウント

1. Google Cloudで専用のプロジェクトとサービスアカウントを作成し、**Google Search Console API** と **Google Analytics Data API** を有効にします。APIを有効にする担当者には必要に応じて `roles/serviceusage.serviceUsageAdmin`、サービスアカウントを作成する担当者には対応する管理権限が必要ですが、これらを実行用サービスアカウントに付ける必要はありません。
2. 実行用サービスアカウントには、GCPプロジェクトのOwner、Editor、Viewer等の広いIAMロールを付けません。今回のアクセス権はGSCとGA4の各プロパティで付与します。JSON鍵認証のため `Service Account Token Creator` も不要です。組織ポリシーが鍵の作成を禁止している場合は、この方式をそのまま使用できません。
3. GSCの対象プロパティで **設定 → ユーザーと権限 → ユーザーを追加** を開き、JSON内の `client_email` を追加します。Search Analytics参照に必要な読み取り権限として「制限付き」から始め、対象APIで閲覧できることを確認してください。所有者権限やインデックス登録等の書き込み権限は不要です。本体のOAuthスコープは `webmasters.readonly` です。[1] [2]
4. GA4の **管理 → プロパティのアクセス管理** で同じ `client_email` を追加し、プロパティの **閲覧者 / Viewer** にします。管理者・編集者は不要です。本体は `analytics.readonly` でData APIを利用します。GA4測定ID `G-...` ではなく、数値のプロパティIDを確認してください。[3]
5. サービスアカウントJSON鍵を発行し、下記のGitHub Secretに登録します。JSON鍵をローカル作業ツリー、`dist/`、PR、Actions artifactへ保存しないでください。本体はJSONを環境変数からメモリ上で読み込みます。

### Geminiの接続先・モデル

`GEMINI_API_KEY` の形式にかかわらず、既定では **Gemini Developer API** に接続します。`AQ.` で始まるキーでも `vertexai=False` を明示し、`https://generativelanguage.googleapis.com/` と `api_version=v1beta` を固定します。任意のRepository Variable `GEMINI_BACKEND` を **`vertex` に明示設定した場合だけ** `vertexai=True` とし、`https://aiplatform.googleapis.com/` と `v1` を使います。プロジェクトID・リージョン・ADC認証情報をAPIキーと同時に渡しません。VertexのAPIキーモードはグローバルのpublisher endpointに接続します。[13]

`AQ.` という文字列だけでAPIの利用許可先までは確定できません。Google Cloudのサービスアカウントに紐付いたauthorization keyは、許可・制限に応じてVertex AIやGemini Developer APIで使用されるため、キーのAPI制限と接続先を一致させてください。`GEMINI_BACKEND` の省略・空文字・`developer` はDeveloper接続です。従来の `auto` も互換性のため受け付けますが、キー形式の自動判定はせずDeveloperへ接続します。旧値 `vertexai` や未知の値は安全な設定エラーで停止し、Vertexを選ぶ別名としては受け付けません。ローカル実行時も同名の環境変数が利用できます。[14]

第1候補は **`gemini-3.8-flash`** です。任意のRepository Variable `GEMINI_MODEL` で第1候補を明示設定できます。Developer APIでは、503の再試行を使い切った場合または404の場合に、**登録済みSecretで実際のJSON生成に成功した安定Flash系モデル** `gemini-3.5-flash-lite` → `gemini-3.1-flash-lite` の順にフォールバックします。接続先や認証情報は変更しません。Vertex側に、Developerでしか成功確認できていない候補を自動流用しません。[16] [17] [19] [22]

HTTP 503・429・408・504とタイムアウトは、初回に加えて最大3回、**10秒 → 20秒 → 40秒** 待って再試行します。SDK 1.75.0では `retry_options` 未指定だと再試行されないため、SDK側を `HttpRetryOptions(attempts=1)` に固定し、アプリ側の再試行だけを使います。400・401・402・403は設定・認証・課金の問題として即停止し、再試行やモデル変更で回避しません。429・タイムアウトの再試行を使い切った場合も別モデルへ逃がしません。フォールバック条件は503・404だけです。[20]

Gemini 3系は `thinking_level=LOW` を使い、2.5系の手動指定にだけ `thinking_budget=1024` を使います。JSON生成と既存の厳密検査は維持し、意味上の形式修復は各モデルにつき最大1回です。通信再試行の上限3回は同じモデルの形式修復と共有します。各リクエストのタイムアウトは90秒、生成全体には15分の期限を設け、API呼び出し・待機前に検査します。期限直前の1リクエストが最大90秒延びる可能性はありますが、無限に待ち続けません。全候補の失敗・検証不合格時は、ソースを更新せず失敗を正しく報告します。障害を隠して緑にする処理はありません。

SDKは `google-genai>=1.75.0,<2.0.0` を利用します。ログには接続先・候補モデル・APIバージョン・安全なステータス・再試行番号と待機秒数・実際に生成成功したモデルを出し、APIキーや生エラー本文は出しません。ローカルの `GEMINI_FALLBACK_MODELS` 環境変数で最大2件の安定Flash IDをカンマ区切り指定できます。未設定なら組込み候補、明示空文字ならフォールバックなしです。preview・latestなどの可変IDやFlash以外は代替候補に受け付けません。[18]

### 接続先・モデルを実測する手動診断

`SEO / AIO Gemini API probe` は手動実行だけの診断workflowです。既存の `GEMINI_API_KEY` をActions内の環境変数として読み、両APIのモデル一覧と、候補ごとの短い `generate_content` を実測します。モデル一覧に掲載されただけでは生成成功とみなしません。通常の診断は3.8 Flash・3.6 Flash・3.5 Flash-Liteを両APIで確認し、`fallback_only=true` はDeveloperの3.5 Flash-Lite・3.1 Flash-Liteだけを追加確認します。実APIの少額課金・割当消費は発生し得ますが、HTML・sitemap・PRは変更せず、Secret・生レスポンス・生成本文は保存しません。

2026年12月3日の実測では、Developerのモデル一覧は成功、3.8 Flashと3.6 Flashの生成は `503 / UNAVAILABLE / MODEL_HIGH_DEMAND`、3.5 Flash-Liteと3.1 Flash-LiteのJSON生成は200で成功しました。Vertexの生成は `403 / SERVICE_DISABLED` でした。原因は「キーが全APIで使えない」ことではなく、Developerの第1候補の混雑に対して再試行・動作済み代替候補がなかったことです。[21] [22]

Developer接続で403が出た場合は、**APIキーを作成したプロジェクト**の [Generative Language API](https://console.cloud.google.com/apis/library/generativelanguage.googleapis.com) の有効化、キーのAPI制限が `generativelanguage.googleapis.com` を許可すること、Developer API側で必要な課金・割当を確認します。Vertex AI APIの有効化やVertex専用ロールの追加でDeveloper APIの接続先を変更することはありません。

Vertexで403が出た場合は、APIキーのAPI制限が `aiplatform.googleapis.com` を許可すること、対象プロジェクトのVertex AI API・課金が有効なこと、キーにバインドされたサービスアカウントに必要なVertex AI推論権限（一般的には `roles/aiplatform.user`）があることを確認します。GSC・GA4用の `GCP_SA_KEY` をGemini認証へ流用したり、そのアカウントへ自動で権限を追加したりはしません。Googleは本番利用にはADC認証を推奨していますが、本構成では指定のAPIキー方式を維持しています。[13] [14]

ログの `reason=SERVICE_DISABLED` は、Google側が対象サービスを未有効化として拒否したことを示します。ログの `backend=developer` ならGenerative Language API、`backend=vertexai` なら [Vertex AI API](https://console.cloud.google.com/apis/library/aiplatform.googleapis.com) を、キーを作成したプロジェクトで有効にし、反映後に `dry_run=true` を再実行してください。別プロジェクトのAPIを有効にしても解消しません。`API_KEY_SERVICE_BLOCKED` はキーのAPI制限、`IAM_PERMISSION_DENIED` はバインド先の権限を確認します。これらの分類だけを固定文字列で表示し、プロジェクト番号等のエラー詳細は公開しません。

### GitHub Secrets

リポジトリの **Settings → Secrets and variables → Actions → Repository secrets** に次を登録します。値はworkflowやドキュメントに直書きしません。

- `GCP_SA_KEY`: サービスアカウントJSON全体。base64化せずJSONのまま登録します。
- `GSC_SITE_URL`: GSCで登録済みのプロパティ識別子。ドメインプロパティなら `sc-domain:site-speedup.com`、URLプレフィックスなら `https://site-speedup.com/` のように登録値と一致させます。
- `GA4_PROPERTY_ID`: 数値のGA4プロパティID。測定IDではありません。
- `GEMINI_API_KEY`: 接続先で利用を許可されたAPIキー。`AQ.` 形式でも既定はDeveloper APIです。Vertex専用キーを使う場合だけ `GEMINI_BACKEND=vertex` を明示します。

Secretの値や登録の有無をログに出して確認しないでください。403等はAPI有効化、プロパティへのサービスアカウント追加、スコープ、キーの制限を確認します。GSCにデータが無い、対象ページの表示回数が足りない、クエリが匿名化されている等の場合、正常終了でもPRを作成しないことがあります。

外部GitHub連携がSecret APIで `403 Resource not accessible by integration` となる場合、その連携からSecretを上書きできません。リポジトリ管理者が上記の設定画面で既存の `GEMINI_API_KEY` を編集・保存してください。キーをworkflow、ソース、コマンド引数、ログ、返信へ貼り付けて代替しないでください。Secret更新前のdry-runと新しいキーによる実API検証は区別します。

GSCのHTTP 400は、まず `GSC_SITE_URL` の形式とGSC管理画面の登録値を照合してください。`site-speedup.com` だけ、`sc-domain:https://site-speedup.com/`、URLプレフィックスの末尾 `/` 欠落等は正しいプロパティ識別子ではありません。本体は対象サイトの識別子形式を事前検査し、前後の空白だけ除去します。ログは処理段階と固定のエラー分類だけを表示し、Secret値やAPIの生エラー本文は表示しません。

## GitHubの権限とレビュー

**Settings → Actions → General → Workflow permissions** の **Allow GitHub Actions to create and approve pull requests** を有効にします。この許可は設定済みですが、レビュー承認処理は実装していません。組織・Enterpriseポリシーで禁止される場合は上位設定も確認してください。[4]

リポジトリ既定のWorkflow permissionsは読み取り専用のままで構いません。workflow最上位は `permissions: {}` とし、生成jobだけに `contents: write` と `pull-requests: write` を明示しています。purge jobは `contents: read`、`pull-requests: read`、`deployments: read` だけです。

### 自動マージの切替と安全停止

**Settings → Secrets and variables → Actions → Variables → Repository variables** で `AUTO_MERGE_ENABLED` を設定します。値が `true` の場合だけONです。`false`、未設定、その他の値はすべてOFFです。定期・手動の両方に適用し、`dry_run=true` はどの値でもPR作成・マージを行いません。導入時はOFFのまま検証します。外部連携でVariables APIが403になる場合、その連携から値を保存できないため、管理者が画面で `false` を登録してください。未設定でも安全側のOFFです。

OFFなら従来どおり `base: main` のdraftを作成し、人が根拠・表示・差分を確認してからReady for reviewへ切り替え、マージします。ONなら生成前と生成後の全Pythonテスト、計算機テスト、静的ビルド、既存リンク保護、マーカー外本文・既存JSON-LD・sitemap対象外の完全保持検査を通過した場合に限り、通常PRを作成します。

マージ前は短い待機を挟み最大3回まで `gh pr merge --squash --delete-branch` を試みます。検証済みhead SHAの一致とmainの変更がないことを再確認し、権限不足・競合・保護ルール・head差し替え・main更新時はPRを残して停止します。`--admin` や強制マージは使用しません。マージ失敗後の次回実行も、openな `auto-seo/` PRがある限り新しいPRを作りません。既存PRを自動再検証・再マージする運用にはしていません。

GitHubの `GITHUB_TOKEN` が発生させるpush・PR closedイベントは、原則として別Actionsを起動しません。本サイトは別のデプロイActionsではなく、外部のCloudflare Workers & Pages AppによるGit連携が `main` の更新を検知して公開する構成です。Actions botがpushしたPRブランチでもPagesチェックが起動済みであることを確認しています。自動PRの別CIが承認待ちになる場合や、branch protectionの承認必須設定によりマージできない場合はPRを残します。PATの追加や保護設定の緩和は行いません。[5] [6]

## ローカル確認とdry-run

APIを一切使わないmock unit testsと静的ビルドは、次のように実行します。`PYTHONDONTWRITEBYTECODE=1` はPythonの `__pycache__` 作成を抑止します。

```bash
python3.12 -m pip install -r scripts/requirements.txt
PYTHONDONTWRITEBYTECODE=1 python3.12 -m unittest discover -s tests -p 'test_seo_aio*.py'
npm run build
```

mock unit testsは実GSC・実GA4・Geminiへアクセスせず、API課金は0です。ただし依存パッケージのインストールには通常ネットワークを使います。mock合格は認証、実APIの制限、本番データの品質や生成結果の事実性を保証しません。GitHub workflowもmockテストとビルドを実行してからPRを作成します。Nodeパッケージに依存しない現在の静的ビルドには `npm install` は不要です。

実APIを使うローカルdry-runは、4つの環境変数をSecret管理手段で設定したうえで、リポジトリルートから実行します。

```bash
PYTHONDONTWRITEBYTECODE=1 python3.12 scripts/seo_aio_optimizer.py \
  --dry-run true --report-dir /tmp/seo-aio
```

**dry-runはオフラインmockではありません。** GSCとGA4を読み、対象ページが選ばれるとGeminiへ本文と検索クエリ・集計値を送信して生成します。Geminiの課金・割当消費と外部データ送信は発生し得ます。意味上の検証は各モデルで初回と修復1回まで行い、通信再試行とモデル切り替えもあるため、1回分だけの費用とは限りません。Google側の利用条件とデータ取扱いを確認してください。

形式検証で停止した場合、`Gemini: validation_failed` に実利用モデル、試行番号、`TEXT_LENGTH` や `JSON_LD_MISMATCH` 等の固定分類、定義文の文字数、`definition` / `points[0]` / `faqs[1].answer` 等の固定フィールド名だけを表示します。生レスポンスや例外本文は出さず、具体的な検証分類・文字数・失敗項目を修復指示へ返します。生成JSON schemaのdescriptionにも項目ごとの制約を記載し、定義文は料金数値・容量・個別オプションを避けて短く説明するよう指示します。検証基準を緩めたり、不合格の出力を成功扱いにしたりしません。

dry-runの本体はHTML、sitemap、レポートを一切作成・更新せず、分析・生成結果をstdoutへ出します。Actions内では機械連携用の `$GITHUB_OUTPUT` へのメタデータ追記だけは行い、`changed=false` とします。依存インストールや `npm run build` が作る環境・無視対象 `dist/` は、本体の無書き込み保証とは別です。workflowは追跡ファイルの差分と未追跡ファイルがないこと、dry-runレポートが存在しないことを検査します。冒頭の `model` は第1候補であり、フォールバック時の実利用モデルは `Gemini: generation succeeded` のログで確認します。

非dry-runでは次のコマンドをworkflowが実行します。ローカルで実行する場合も、`--report-dir` は必ずリポジトリ外にします。

```bash
python scripts/seo_aio_optimizer.py --dry-run false --report-dir "$RUNNER_TEMP/seo-aio"
```

変更がある非dry-runで `report.json` と `pr-body.md` が作られます。前者の連携キーは `changed` boolean、`target_file` string、`sitemap_file` stringまたはnull、`url`、`score`、`date` です。`date` はJSTの日付 `YYYY-MM-DD` です。集計値等の補足キーもあります。変更なし・対象なしの場合、レポートが存在しないことがあるため、workflowは `changed=true` の場合だけ読みます。本体は `$GITHUB_OUTPUT` に `changed`、`target_file`、`sitemap_file` を渡し、sitemapなしは空文字にします。

レポートは `$RUNNER_TEMP/seo-aio` にだけ置き、artifactへアップロードせず、job末尾で削除します。PR本文は `gh pr create --body-file "$RUNNER_TEMP/seo-aio/pr-body.md"` で読み込み、本文をshellコードに展開しません。

## 集計と採点式

集計期間はJST実行日の3日前までの28日間です。GSCは確定データのページ集計をページネーションして取得し、候補選定後にそのルートのページ×クエリを別取得します。GA4は `hostName=site-speedup.com` に絞り、`pagePath`、`screenPageViews`、`userEngagementDuration`、`sessions` を取得します。両者をquery・fragment・末尾スラッシュを正規化したパスで結合します。

GSCの表示回数を `I`、クリック数を `C`、表示回数加重の平均掲載順位を `P` とします。`CTR=C/I` です。GA4の `PV=screenPageViews`、`E=userEngagementDuration/sessions` を使い、次の式で採点します。

```text
rank = 1 if 4 <= P <= 15 else 0
ctrLoss = max(0, 1 - CTR / 0.02)
engagementLoss = max(0, 1 - E / 45) if PV >= 10 and sessions > 0 else 0
score = round(ln(1 + I) * (1 + 2*rank + 2*ctrLoss + 1.5*engagementLoss), 6)
```

表示回数50未満のページを除外し、実在する対応ソースがあるページの最高スコアを1件選びます。同点なら表示回数の多い順、さらにパス順です。対象ページの表示回数上位クエリ5件を生成に利用します。平均掲載順位4〜15、CTR2%未満、平均エンゲージメント45秒未満を改善機会として重み付けした**独自の優先順位指標**で、Googleの評価スコアや予測増収ではありません。`E` はこのスクリプト独自の「合計エンゲージメント秒 / sessions」であり、GA4 UIの別の平均指標と無条件に同一視しないでください。

GSCは匿名化クエリ、APIの集計・返却制限で全検索を返すとは限りません。GA4とGSCはタイムゾーン、集計・同意条件が異なるため、クリック数とセッション数の一致を期待しません。**採点式・定数・期間を変更するときは、本体の `opportunity_score()` / `date_window()`、mockテスト、この文書を同じPRで同期してください。**

## 生成内容とコミットの制限

追記は結論ファーストの日本語定義文40〜60文字、要点3〜5件、追加FAQ3〜5問と表示FAQに対応するFAQPage JSON-LDです。本文を根拠に生成し、価格・機能・効果等の新規事実を自動で保証しません。生成JSONの形式、文字数、FAQ数、表示とJSON-LDの一致等を検査し、不正な生成結果は反映しません。FAQリッチリザルトやAI引用への掲載を保証しません。

生成プロンプトは既存本文・公式事実と矛盾する数値・単位・課金周期・適用条件を禁止します。「全プラン」「すべてのプランで」などの一般化を流用せず、料金・容量・DRM・動的ウォーターマークに触れる定義文・要点・FAQ回答には対象プラン名を明記させます。Free・Enterprise等の例外をCreator・Growth・Businessの条件へ混同しません。対象条件が不明な場合は断定を避けます。

独立した検証ルールでも、全プラン等の一般化や、金額・GB/TB・DRM・動的透かしの記述に対象プラン名がない出力を拒否します。固定分類 `UNSCOPED_GENERALIZATION` / `MISSING_PLAN_SCOPE` で修復1回までを許し、再度不合格ならソースを変更せず停止します。この保守的な文字列検査は全事実の正確性を証明するものではなく、公式料金改定・プラン追加への追従は引き続き必要です。API接続・再試行・フォールバックの仕様は変更していません。

Googleは2023年からFAQリッチリザルトを主に信頼性の高い政府・医療サイトへ限定し、一般の商用サイトでは通常表示されないとしていました。さらに2026年5月7日からFAQリッチリザルト自体をGoogle検索に表示しないと公式変更履歴で告知しています。したがって本サイトでFAQPageを追加する目的は表示FAQとの機械可読な整合性であり、GoogleのFAQ拡張表示の獲得ではありません。AI検索の引用も保証しません。仕様確認日: 2026年12月1日。[11] [12]

HTMLの本文は `AI-SEO-AUTO-START` / `AI-SEO-AUTO-END`、headの構造化データは `AI-SEO-AUTO-SCHEMA-START` / `AI-SEO-AUTO-SCHEMA-END` の2領域のみ追加・置換します。既存本文、既存JSON-LD、CSS、CTA、アフィリエイト、動画タグを保持します。sitemapは対象URLの `lastmod` だけを更新します。本文やFAQの重複、事実性、実表示は必ずレビューしてください。

workflowのallowlistは、この静的HTMLサイトの `index.html`、`articles/`、`guide/`、`pricing/`、`vimeo-alternative/` 配下の既存HTMLと、任意のルート `sitemap.xml` です。本体にMarkdown対応があっても、現在のworkflowはMarkdownをコミット対象にしません。公開構造を追加する場合は、allowlistとpurgeのURL変換をレビューして更新します。

実際の追跡差分が `report.json` と `$GITHUB_OUTPUT` の許可対象に収まること、対象HTMLが変更されていること、未追跡ファイルやモード変更等がないことを検査します。`git add` は報告されたHTMLとsitemapだけに限定し、ステージ後にも変更集合が一致することを検証します。`git add .` は使いません。sitemapの `lastmod` が既に当日なら、許可ファイルであっても実差分に含まれないことがあります。レポート、APIデータ、鍵、Python cache、`dist/`、workflow、docs等に予期しない差分があればpushを拒否します。

## 公開データとログの注意

**publicリポジトリでは、ActionsのstdoutとPR本文を外部の人が閲覧できます。** dry-runも対象URL、選定スコア、対象検索クエリ、集計値、生成内容をstdoutへ出します。非dry-runのPR本文にも対象クエリや集計が含まれます。Secretマスキングは検索クエリ等の分析データを自動的に秘匿する仕組みではありません。

公開してはいけない検索語、個人情報、事業データが含まれる場合は、本番実行を有効にする前に出力の匿名化・削除方針を実装してください。ログとPRの保持期間・閲覧範囲も確認します。`set -x`、環境変数一覧、HTTPの生レスポンス、鍵JSONの表示は追加しないでください。生APIデータやSecretをcommitやartifactへ残す処理は実装していませんが、必要な要約をログ・PRへ公開することとは区別します。

## Cloudflare Pagesデプロイ後の任意purge

Cloudflare PagesのGitHub連携は引き続き `main` の更新で本番deployします。このworkflowからPagesへのdeploy操作は行いません。PagesのProduction branchを `main`、ビルドコマンドを `npm run build`、出力ディレクトリを `dist` とする既存設定を確認してください。[6]

Pagesには標準のキャッシュ・再検証動作がありますが、カスタムドメインのCache Rules等が作るzoneキャッシュは別で、古い応答が残る場合があります。以下のpurgeはこの補助対策であり、Pages標準動作やブラウザキャッシュの消去とは異なります。マージ直後や固定の数十秒待機ではdeploy前にpurgeしてしまうため、その方法は使いません。[7]

有効にする場合だけ、次のRepository secretsを登録します。片方でも未設定なら通知して正常スキップします。

- `CLOUDFLARE_ZONE_ID`: `site-speedup.com` のzone ID。
- `CLOUDFLARE_API_TOKEN`: 対象zoneだけの **Zone → Cache Purge → Purge** 権限を持つAPI token。Global API keyやアカウント全体の権限は不要です。[8]

さらにRepository **Variables** に `CLOUDFLARE_PAGES_ENVIRONMENT` を登録します。値はGitHub Deployments APIに現れる本番Pages環境名と**完全一致**させます。名称は実際の連携から確認し、推測したpreview環境名を設定しないでください。この変数がない場合も安全のためpurgeしません。必要な場合のみ `CLOUDFLARE_PAGES_APP_SLUG` を登録できます。既定値は公式Appの `cloudflare-workers-and-pages` で、既存連携が別slugなら信頼できるCloudflare公式Appであることを確認して合わせます。

purge jobは、同一リポジトリの `auto-seo/` ブランチから `main` にマージされたPRの `pull_request: closed` で起動します。GitHub Deployments APIから**一致するmerge SHA・本番環境・Cloudflare Appの最新deployment statusがsuccess**となるまで、API呼び出し時間を含めて最大5分待ちます。確認不能・API権限不足・タイムアウトの場合は警告してpurgeをスキップします。単にPRがマージ済みであるだけでは実行しません。[9] [10]

遅いdeployに対応するため、`deployment_status: success` イベントも受けます。こちらではdeployment SHAに対応するPRをAPIで照合し、マージ済み・base `main`・head `auto-seo/`・同一リポジトリのPRが1件であることを再確認します。通常PRやpreview deploymentでのpurgeを避けます。重複した成功イベントによる同じURLの再purgeはあり得ます。

**Cloudflareの連携がGitHub check runsだけを出し、Deployment/statusを公開しない構成では、成功確認ができないためこの任意purgeは実行されません。** check runの成功や曖昧な「build完了」を本番配置完了とみなすfallbackは設けていません。Pages標準動作は引き続き利用できます。必要なら別途Pages APIで本番deployのsource SHAを確認する連携を実装するか、管理画面で本番deploy完了を確認後に担当者がpurgeします。[6]

purge対象はマージ済みPRの実diffから安全に求めます。変更は既存HTML1ページと任意の `sitemap.xml` だけ、変更種別はmodifiedだけであることを再検証します。`index.html → /`、`guide/index.html → /guide/`、`articles/example.html → /articles/example` のようにPagesのルート規則でURLへ変換し、変更ページ、HTML元URL、トップページ、`https://site-speedup.com/sitemap.xml` を `files` 配列へ指定します。**zone全体の `purge_everything` は使いません。** カスタムcache keyや別ホスト、独自リダイレクトがある場合は、このURL集合だけでは足りないため設定を見直してください。[7] [8]

Cloudflare APIのHTTP成功と `success: true` はリクエスト受理を意味し、対象が元々cacheされていたかを保証しません。確認が必要なら本番URLの本文、更新日時、応答ヘッダを確認してください。purge APIが失敗した場合はjobを失敗にし、Secretを含み得る生レスポンスはログに出しません。[8]

## 初回実行と通常レビュー

初回は自動マージOFFのまま手動 `dry_run=true` で、実API認証、対象選定、生成結果、ビルドが成功し、ソース差分やPRが作成されないことを確認します。これはAPI課金とデータ送信を伴います。次に `dry_run=false` で1ページのdraft PRが作成されることを確認します。出力データがpublic公開可能であり、根拠と条件の検査が運用に適していることを判断してから、必要な場合だけ `AUTO_MERGE_ENABLED=true` へ切り替えます。

PRレビューでは対象URLとソースの対応、集計期間とスコア、既存本文・既存構造化データの保持、追加FAQの重複と価格・機能の根拠、スマートフォンでの表示、sitemapの対象lastmodを確認します。必要な修正は人が行い、通常のレビューを経てマージします。マージ後にPagesの本番deployを確認し、purgeを有効にした場合は成功または安全スキップの理由をActionsログで確認します。

## References

[1]: https://developers.google.com/webmaster-tools/v1/how-tos/authorizing "Search Console API authorization and read-only scope"
[2]: https://support.google.com/webmasters/answer/7687615?hl=en "Search Console users and permissions"
[3]: https://developers.google.com/analytics/devguides/reporting/data/v1/quickstart "Google Analytics Data API quickstart"
[4]: https://docs.github.com/en/repositories/managing-your-repositorys-settings-and-features/enabling-features-for-your-repository/managing-github-actions-settings-for-a-repository "GitHub repository Actions permissions and PR creation setting"
[5]: https://docs.github.com/en/actions/concepts/security/github_token "GitHub token workflow event behavior"
[6]: https://developers.cloudflare.com/pages/configuration/git-integration/github-integration/ "Cloudflare Pages GitHub integration and check runs"
[7]: https://developers.cloudflare.com/pages/configuration/serving-pages/ "Cloudflare Pages routing and caching defaults"
[8]: https://developers.cloudflare.com/api/resources/cache/methods/purge/ "Cloudflare Cache Purge API and token permissions"
[9]: https://docs.github.com/en/rest/deployments/deployments "GitHub REST deployments API and SHA filtering"
[10]: https://docs.github.com/en/rest/deployments/statuses "GitHub REST deployment statuses and success state"
[11]: https://developers.google.com/search/blog/2023/08/howto-faq-changes "Google historical FAQ rich result restrictions"
[12]: https://developers.google.com/search/updates "Google Search documentation updates including May 2026 FAQ deprecation"
[13]: https://docs.cloud.google.com/vertex-ai/generative-ai/docs/start/api-keys "Google Cloud API key authentication and production ADC recommendation"
[14]: https://docs.cloud.google.com/docs/authentication/api-keys "Google Cloud authorization keys bound to service accounts"
[15]: https://docs.cloud.google.com/vertex-ai/generative-ai/docs/learn/model-versions "Vertex model lifecycle and Gemini 2.5 Flash retirement"
[16]: https://docs.cloud.google.com/gemini-enterprise-agent-platform/models/gemini/3-8-flash "Gemini 3.8 Flash model ID and supported capabilities on Google Cloud"
[17]: https://aistudio.google.com/docs/models/gemini-3.8-flash "Gemini 3.8 Flash Developer API model ID and capabilities"
[18]: https://docs.cloud.google.com/gemini-enterprise-agent-platform/models/thinking "Thinking levels for Gemini 3 and token budgets for Gemini 2.5"
[19]: https://aistudio.google.com/docs/models "Gemini Developer API model catalog"
[20]: https://aistudio.google.com/docs/troubleshooting "Gemini transient errors and retry strategy"
[21]: https://github.com/jugaad-dax/gumlet-japan-guide/actions/runs/47074351891 "Registered-key API and model inference probe on December 3 2026"
[22]: https://github.com/jugaad-dax/gumlet-japan-guide/actions/runs/47074780735 "Successful Developer API inference for two stable Flash-Lite fallback models"
