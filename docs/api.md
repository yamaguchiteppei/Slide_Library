# API仕様

ベースパスは `/api`。Python/FastAPIで登録・一覧・詳細・簡単な検索を提供する。実装済みのリクエスト・レスポンスは `/api/docs` のOpenAPIとSwagger UIでも確認できる。後半の解析情報などは将来の設計案である。

## ページの一覧・検索・表示（フェーズ1）

APIでいうページは、PDF/PPTXの1ページを表すスライド資産である。Web UIとエージェントは同じAPIを利用する。一覧・検索では候補選択に必要な軽い情報を返し、資料情報を含む詳細は選択したページについて取得する。

| メソッド・パス | 入力 | 応答 |
| --- | --- | --- |
| `GET /api/pages` | `limit`, `offset` | `200` とページ一覧 `PageSummaryList` |
| `POST /api/pages/search` | `query`, `filters`, `limit`, `offset` | `200` と検索結果 `PageSummaryList` |
| `GET /api/pages/{pageId}` | ページID | `200` と `Page`。存在しなければ `404` |
| `GET /api/pages/{pageId}/preview` | ページID | プレビュー画像。存在しなければ `404` |
| `PUT /api/pages/{pageId}/tags` | `{ "tags": string[], "revision": number }` | タグを置き換え、`200` と更新後の `Page`。存在しなければ `404`、版が古ければ `409` |

`PageSummary` には `id`, `documentId`, `pageNumber`, `heading`, `summary`, `tags[]`, `revision`, `slideRole`, `slideRoleCandidate`, `previewUrl` と、候補選択に必要な `document` の `id`, `title`, `authors[]`, `folderPath[]` を含める。`PageSummaryList` は `items`, `total`, `limit`, `offset` を持つ。一覧・検索の共通レスポンス例：

```json
{
  "items": [
    {
      "id": "page-001",
      "documentId": "document-001",
      "pageNumber": 2,
      "heading": "研究背景",
      "summary": "研究課題を説明するサンプルページ",
      "tags": ["テキスト平易化"],
      "revision": 0,
      "slideRole": null,
      "slideRoleCandidate": "background",
      "previewUrl": "/api/pages/page-001/preview",
      "document": {
        "id": "document-001",
        "title": "サンプル発表資料",
        "authors": ["サンプル作成者"],
        "folderPath": ["論文読み会", "2025"]
      }
    }
  ],
  "total": 1,
  "limit": 20,
  "offset": 0
}
```

`POST /api/pages/search` のリクエスト例：

```json
{
  "query": "研究背景",
  "filters": {
    "tag": "背景",
    "author": "サンプル著者",
    "folderPath": "論文読み会/2025"
  },
  "limit": 20,
  "offset": 0
}
```

`query` は空白で区切った各語を資料タイトル・ファイル名・著者・ページの見出し・概要・抽出全文に部分一致させる。語ごとに一致する場所が異なってもよい。各語は順不同で、Unicode NFKC 正規化と大文字小文字を無視して比較する。全文では、スライド内の改行で分かれた日本語の語もつなげて照合する。全文は一覧・検索・詳細の応答に含めない。`filters.tag` はページのタグ名に完全一致、`filters.author` は資料の `authors[]` に含まれる著者名に完全一致、`filters.folderPath` は階層の前方一致とする。各条件は任意で、複数条件はANDで組み合わせる。条件がなければ全ページを検索対象とし、該当しなければ空の `items` と `total: 0` を返す。自由文の意味検索や `visualType` などの条件は、対応するメタデータと検索処理を追加する段階で拡張する。

`limit` は省略時20、最大100、`offset` は省略時0とする。どちらも整数で、`limit` は1以上、`offset` は0以上。範囲外は `400`。`total` は絞り込み後・ページ分割前の件数とする。一覧・検索とも資料タイトル（NFKC正規化・小文字化した文字コード順）、資料ID、ページ番号の順に並べてから `offset` と `limit` を適用する。

`GET /api/pages/{pageId}` は `PageSummary` の項目に加え、`document.fileName` と `document.format` を含む `Page` を返す。`document.id` は `documentId` と一致する。解析情報やEmbeddingの生ベクトルは含めない。

`Page.document.coverHeading` には表紙の大きな見出しの抽出候補を文字列で返す。抽出できない場合は `null`。表示中ページの `heading` とは別の資料全体の情報である。既存の `authors[]` は画面上で「作成者」と表記し、紹介対象の論文著者とは区別する。`authors[]` が空の場合、`Page.document.creatorCandidate` と `creatorCandidateSource`（`cover` / `filename`）に表紙またはファイル名から得た未確認の候補を返す。候補がない場合はどちらも `null`。作成者フィルタは引き続き確認済みの `authors[]` に一致させる。自由文検索はファイル名も対象に含める。

`slideRoleCandidate` は見出しから判定した未確認の役割で、一覧・検索・詳細の各応答に含める。`slideRole` は利用者が確認した値で、未確認なら `null`。候補は保存済みの `tags[]` に追加しない。見出しから判定できない場合の候補は `null` とする。

登録直後のページの `tags` は空配列とし、ユーザーが `PUT /api/pages/{pageId}/tags` で付ける・修正する。空配列を送るとタグをすべて外す。`revision` はページの版番号で、タグや役割を更新するたびに1増える。タグの更新では、編集の元にした応答の `revision` を必ず送る。現在の版と異なる場合は保存せず `409` を返すので、`GET /api/pages/{pageId}` で最新のタグを確認してからやり直す。`revision` がないリクエストは `422` とする。タグは前後の空白を除いた空でない文字列とし、重複や空文字列を含む場合は `400` とする。

## 資料単位の探索と詳細画面

`Document` は登録したPDF/PPTXの資料全体、`Page` はその中の1ページを表す。`documentId` は資料全体のID、`pageNumber` はその資料内での1始まりのページ番号、`pageId` はページ固有のIDである。

`POST /api/documents/search` は、条件に一致するページを含む資料を返す。リクエストは `POST /api/pages/search` と同じ形で、`limit`・`offset`・`total` は資料の件数で数える。条件がなければ全資料を返す。並び順はページ検索と同じ資料タイトル順とする。

```json
{
  "items": [
    {
      "document": { "id": "document-001", "title": "サンプル発表資料", "authors": [], "folderPath": [], "category": null, "presentationYear": null },
      "page": { "id": "page-001", "pageNumber": 2, "previewUrl": "/api/pages/page-001/preview" },
      "matchedPages": 3
    }
  ],
  "total": 1,
  "limit": 20,
  "offset": 0
}
```

`page` は一致したページのうち最初のもので、代表画像に使う（例では `PageSummary` の一部の項目を省略した）。`matchedPages` は資料内で一致したページ数とする。

資料詳細では、検索に一致したページ以外も含めて同じ資料の全ページをたどれるよう、次のAPIを利用する。

| メソッド・パス | 入力 | 応答 |
| --- | --- | --- |
| `GET /api/documents/{documentId}/pages` | 資料ID、`limit`、`offset` | `200` と `PageSummaryList`。資料が存在しなければ `404` |

`limit`・`offset` は `GET /api/pages` と同じ規則とする。`items` は `pageNumber` 昇順とし、同じ番号がある場合は `id` 昇順で並べる。`total` はその資料に属する全ページ数で、登録済みだがページ生成前の資料には空の `items` と `total: 0` を返す。呼び出し側は必要に応じてページ分割して全ページを取得する。代表画像には取得したページの `previewUrl` を使う。`GET /api/pages/{pageId}` は選択した1ページの詳細、`GET /api/documents/{documentId}` は資料の取込状態の取得に使う。

画面はスライド・資料とも12件ずつ取得し、「さらに表示」で続きを取得する。件数には各APIの `total` を使う。資料内ページ一覧APIは、資料全体を開いたときの移動に使う。

検索条件は `query`・タグ・著者・元フォルダと、[検索メタデータのAPI](#検索メタデータのapi)で定める資料区分・発表年・スライドの役割である。項目と値の意味は[データ設計](data-model.md)にまとめる。

Backendは登録したPDF/PPTXをページ画像とテキストに変換し、ページ一覧・検索・詳細・資料内ページ一覧・プレビューから参照できる。画像からの文字認識は行わないため、文字を含まないページの見出し・概要・抽出全文は空文字列になる。

## 検索メタデータのAPI

`PageSummary` と `Page` は `slideRole`・`slideRoleCandidate` を、各応答の `document` は `category`・`presentationYear` を持つ。`Page.document` にはさらに `titleConfirmed` と `origin: { "kind": "upload" | "google_drive" }` を含める。各応答の `document` は、未確認の項目に限り推定値 `authorCandidates[]`・`categoryCandidate`・`presentationYearCandidate` を持つ。項目がない既存データは `null`、`titleConfirmed: false`、`upload` として読む。DriveのIDは応答に含めない。

### 絞り込み

`POST /api/pages/search` の `filters` に次の条件を追加する。条件は任意で、既存の条件とANDで組み合わせる。

| 条件 | 一致のしかた |
| --- | --- |
| `category` | 資料区分に完全一致 |
| `presentationYear` | 発表年に完全一致 |
| `slideRole` | 確認済みの役割に完全一致 |
| `includeCandidates` | `true` の場合、作成者・区分・発表年・役割のうち未確認の項目は、推定値でも一致させる。確認値がある項目は確認値だけで判定する。既定は `false` |

```json
{
  "query": "モデル構造",
  "filters": {
    "category": "research_presentation",
    "presentationYear": 2026,
    "slideRole": "method",
    "includeCandidates": true
  }
}
```

### 絞り込みの候補

`GET /api/search/facets?field=...&q=...&limit=50&offset=0`

| `field` | 値 | 並び順 |
| --- | --- | --- |
| `authors`, `tags` | 名前 | 名前順 |
| `folders` | 各階層を `/` でつないだ `folderPath`。親フォルダも候補に含める | 名前順 |
| `categories`, `slideRoles` | 値のコード | 定義順 |
| `presentationYears` | 西暦年（数値） | 新しい順 |

応答は `items`, `total`, `limit`, `offset` を持つ。`items` は `[{ "value": "論文読み会/2025", "count": 24, "inferred": 0 }]` の形で、`count` はその値で絞り込んだときのページ数、`inferred` はそのうち推定値だけで一致したページ数とする。`q` は値への部分一致で、省略時は全候補を返す。`limit`・`offset` の範囲は一覧APIと同じ。未設定値は含めない。候補は現在の検索条件に依存しない。`includeCandidates=true` を指定すると、`authors`・`categories`・`presentationYears`・`slideRoles` で推定値も数える。不明な `field` は `422`。

### 登録と訂正

`POST /api/documents` は任意の `category` と `presentationYear` を受け取る。

| メソッド・パス | 本文 | 応答 |
| --- | --- | --- |
| `PATCH /api/documents/{documentId}/metadata` | `title`, `authors`, `category`, `presentationYear` の一部 | `200` と更新後の資料情報 |
| `PATCH /api/pages/{pageId}/metadata` | `slideRole` | `200` と更新後の `Page` |

省略した項目は変更しない。`category`・`presentationYear`・`slideRole` の `null` は未設定に戻し、`authors: []` は作成者を空にする。送った項目は、空にした場合も確認済みとして `reviewedFields`（役割は `slideRoleReviewed`）に記録し、以後は推定値を返さない。`title` を送ると `titleConfirmed` を `true` にする。空のタイトル、空または重複した作成者は `400`、範囲外の値と未知の項目は `422`、解析が完了していない資料と存在しないIDは `404` とする。更新はメタデータロック内で読み取り・変更・保存を行う。元フォルダと `origin` は変更できない。

## Driveからの一括取り込み（実装済み）

サーバー側のサービスアカウント設定は[README](../README.md#研究室のgoogle-drive接続)を参照する。起動時と既定300秒ごと（前ジョブ終了後）に、設定フォルダと全サブフォルダを自動取り込みする。画面からの手動一括登録も利用できる。

| メソッド・パス | 入力・応答 |
| --- | --- |
| `GET /api/drive/files?folderId=...&pageToken=...` | 両引数は任意。省略時は設定したルートフォルダ。`path: [{id,name}]`, `items: [{id,name,mimeType,size?}]`, `nextPageToken: string or null`。最大100件のDrive結果から対応形式を抽出するため、空でも次ページがある場合がある |
| `POST /api/imports/google-drive` | JSON `{ "folderId": "...", "includeSubfolders": true, "requestId": "UUID" }`。`folderId` 必須。子フォルダは既定で含む。`requestId` 省略時はサーバー生成。`202` とジョブ情報を返す |
| `GET /api/imports/google-drive/latest` | 設定したルートを対象とする最新ジョブ。手動・自動共通。存在しなければ `null`。クライアントID・鍵・トークンは返さない |
| `GET /api/imports/{importId}` | ジョブIDから現在の進捗・結果を返す。存在しなければ `404` |

ジョブ情報の例:

```json
{
  "id": "UUID",
  "folderId": "folder-id",
  "includeSubfolders": true,
  "status": "completed",
  "phase": "finished",
  "total": 3,
  "completed": 1,
  "skipped": 1,
  "failed": 1,
  "error": null,
  "items": [
    {"fileId":"a","name":"研究.pdf","status":"completed","documentId":"UUID","error":null},
    {"fileId":"b","name":"提案.pptx","status":"skipped","documentId":"UUID","error":null},
    {"fileId":"c","name":"資料.pdf","status":"failed","documentId":null,"error":"取得できませんでした"}
  ]
}
```

受付時に対象フォルダが許可ルート配下であることを確認し、ファイルの探索・ダウンロード・解析はバックグラウンドで実行する。探索中は `phase: scanning`、対象確定後は `importing` とし、対象件数はPDF・PPTXのみ数える。取り込み済み資料のスキップは `skipped`、対象外の拡張子・ショートカットは件数に含めない。対象が0件でも正常完了する。各ファイルの失敗は残りの処理を止めず、ジョブは部分失敗時も `completed` になる。探索失敗・探索件数超過など継続できない場合は `failed` とジョブの `error` を返す。

上限は同時1ジョブ、資料1,000件、フォルダ1,000個、一覧10,000ページ、各200 MiB、ダウンロード本体合計1 GiB。探索の上限超過は登録開始前に失敗する。容量超過はファイルごとの失敗として報告する。`requestId` が同じ開始操作は同じジョブを返し、対象フォルダや子フォルダ指定が異なる場合は `409`。別のジョブが実行中の場合も `409`。

DriveファイルIDで重複を防ぐ。登録済みの `ready` はスキップ、`pending` は既存の資料IDで解析完了を確認、`failed` は同じ資料IDで取得・解析を再試行する。失敗分を再試行する場合は同じフォルダで新しいジョブを開始する。Drive側の更新を検知して既存の `ready` を上書きする同期機能は含まない。

進捗はJSONに保存し、API起動時に未完了ジョブを再開する。探索中の再起動は探索からやり直す。取得済みの各資料は既存の状態確認APIで確認でき、保存した元のPDF・PPTXは `/api/documents/{documentId}/source` で取得できる。フォルダ階層はサーバーが取得し、Driveの所有者を作成者として登録しない。ジョブのタイトルはファイル名から拡張子を除いた文字列とする。

従来の個別API `POST /api/drive/documents`（`fileId`, `title`, `requestId` 必須、`authors` 任意）は互換性のため残すが、画面は一括取り込みを使う。個別APIにもDriveファイルIDによる重複排除を適用する。

主なエラーは `400`（不正なID・形式・容量超過）、`403`（範囲外・権限不足）、`404`（対象なし）、`409`（再送内容の競合・別ジョブ実行中）、`422`（入力形式不正）、`503`（未設定・認証失敗・レート制限）、`502`（上流通信失敗）。受付前は通常の `{ "detail": ... }`、受付後はジョブまたは各ファイルの `error` に記録する。認証情報をブラウザに返さず、ルート外・ゴミ箱・Google Workspace形式・ショートカットを取り込まない。

## 資料登録（フェーズ1）

`POST /api/documents` は `multipart/form-data` でPDFまたはPPTXを受け取る。フォーム項目は次のとおり。

| 項目 | 必須 | 内容 |
| --- | --- | --- |
| `file` | はい | PDFまたはPPTXのファイル |
| `title` | はい | 資料タイトル |
| `authors` | いいえ | 著者名。複数の場合は同名フィールドを繰り返す |
| `folderPath` | いいえ | 元フォルダ名。上位から順に同名フィールドを繰り返す |
| `requestId` | いいえ | 登録操作ごとのUUID。同一内容の再送を同じ資料IDとして扱う |

ファイル形式とサイズを検証し、受け付けた場合は `202 Accepted` と `{ "id": "document-001", "status": "pending" }` を返す。取込処理の結果は `GET /api/documents/{documentId}` で `pending` / `ready` / `failed` として確認する。無効な形式は `400`、存在しないIDは `404` とする。ページ数は100以下、プレビューの長辺は1600ピクセル以下、プレビュー画像の合計は150 MiB以下とし、超過時は `failed` にする。中断された `pending` の取込はAPI起動時に再開する。初期実装では元ファイル・プレビューを保存領域に、資料・ページ情報をJSONに永続化する。DBへの移行は後続段階で行う。

`requestId` を指定した再送では、ファイル内容と登録情報が同じなら既存の資料IDを返す。異なる内容に同じIDを使った場合は `409` を返す。

登録できるファイルは200 MiB以下のPDF/PPTXとする。

`GET /api/documents/{documentId}` は、取込状態と結果を次の形で返す。`pageCount` は `ready` のときにページ数、それ以外は `null` とする。`error` は `failed` のときに理由を表す文字列、それ以外は `null` とする。

```json
{
  "id": "document-001",
  "status": "ready",
  "pageCount": 12,
  "error": null
}
```

| メソッド・パス | 入力 | 応答 |
| --- | --- | --- |
| `POST /api/documents` | PDF/PPTXと登録情報 | `202` と資料ID・取込状態 |
| `GET /api/documents/{documentId}` | 資料ID | `200` と取込状態・結果。存在しなければ `404` |
| `GET /api/documents/{documentId}/source` | 資料ID | `200` と登録したPDF/PPTX全体を添付ファイルとして返す。資料や元ファイルがなければ `404` |

## 解析情報と元ファイルの参照

候補の表現・構成をエージェントが理解できるよう、`GET /api/pages/{pageId}/analysis` で `slideRole`, `contentType`, `narrativePattern`, `visualType`, `layoutType`, `description` などを取得できる形を想定する。解析項目には、PPTXから抽出した確定情報か、モデルの推定か、人間が確認・修正した値かを区別できる由来と確認状態を持たせる。これらの項目とレスポンス形式は、解析機能を実装する際に定義する。

元ファイルの参照先はページではなく資料に紐づける。`GET /api/documents/{documentId}/source` は登録時のPDFまたはPPTX全体を元のファイル名で返す。元PPTXが登録されていない資料について、PPTXを返すことは保証しない。ページ1枚を独立したPPTXとして抽出する機能は対象に含めない。

削除、意味検索、解析情報のAPIは、各機能を実装する前に詳細化する。検索結果や詳細応答にEmbeddingの生ベクトルやPPTXの内部XMLは含めない。
