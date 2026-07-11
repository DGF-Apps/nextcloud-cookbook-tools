# Recipe JSON 抽出ツール

WebページのURLからレシピ情報を抽出し、`recipe.json` に近い形式のJSONを出力します。

デフォルトの保存先は、レシピ名のディレクトリを作ってその中に `recipe.json` を置く形式です。

## このツールでできること

Nextcloud Cookbook の取り込みに対応していないレシピサイトでも、ページ内容からレシピ情報を取得し、扱いやすいJSONに整形できます。

## セットアップ

```powershell
cd d:\recipes
python -m venv .venv
.\.venv\Scripts\Activate.ps1
pip install -r requirements.txt
```

依存エラー（`ModuleNotFoundError: No module named 'requests'` など）が出る場合:

```powershell
# 有効化中のPythonを確認
python -c "import sys; print(sys.executable)"

# そのPython環境に依存を入れる
python -m pip install -r requirements.txt
```

## 使い方

```powershell
python recipe_extractor.py "https://example.com/recipe-page"
```

出力先を指定する場合:

```powershell
python recipe_extractor.py "https://example.com/recipe-page" -o output\my_recipe.json
```

実際の実行例:

```powershell
python recipe_extractor.py "https://delishkitchen.tv/recipes/207028580079632788" -o extracted_sample.json
```

証明書エラー（`CERTIFICATE_VERIFY_FAILED`）が出る場合:

```powershell
python -m pip install -r requirements.txt --trusted-host pypi.org --trusted-host files.pythonhosted.org
```

## デスクトップUIで使う

```powershell
python web_ui.py
```

Windowsのデスクトップ画面が開きます。

かんたん3ステップで操作できます。

1. URLを入れて「1) 抽出」
2. 内容を確認して必要なら修正
3. 「3) 保存」

既存データを編集したい場合は「保存フォルダを開く」を使って、`recipe.json` があるフォルダを選択してください。
保存済みの `full.jpg` がある場合は、画像入力に自動反映されます。

画面でURLを入力して「抽出」を押すと、取得した内容がフォームに表示されます。

保存前に以下を確認・修正できます。

- レシピ名
- キーワード
- カテゴリ
- 説明
- 材料
- 手順
- 画像URL または PC内パス

編集中は以下の操作が使えます。

- 元に戻す: `Ctrl + Z`
- やり直し: `Ctrl + Y`

画像URLまたはPC内パスを更新すると、右側にサムネイルプレビューを表示できます。
画像入力欄の「ファイル選択」ボタンから、PC内の画像ファイルを直接選ぶこともできます。

JavaScriptで後から表示されるサイト向けに「ブラウザ描画後DOMモード」を用意しています。

- チェックをONにして抽出すると、ブラウザ描画後のDOMから抽出を試みます。
- このモードを使うには Playwright が必要です。
	- `python -m pip install playwright`
	- `playwright install chromium`

保存前チェックで、最低限必要な項目（レシピ名・材料・手順）が空なら保存を止めるようにしています。

内容を確認したら「保存」を押してください。JSONプレビューは保存前にも更新できます。

抽出中・保存中はプログレスバーが表示されます。

保存先を空欄にした場合は、`レシピ名/recipe.json` で保存されます。

UIで保存すると、同じディレクトリに画像も保存します。

- `full.jpg` : 920 x 920
- `thumb.jpg` : 256 x 256
- `thumb16.jpg` : 16 x 16

## 抽出内容

- JSON-LD の Recipe 情報を優先して抽出
- JSON-LD がない場合は HTML からフォールバック抽出
- 以下のような主要フィールドを正規化
- `@context`, `@type`, `name`
- `recipeIngredient`, `recipeInstructions`
- `image`, `url`, `dateCreated`, `id`

## メモ

- Bot対策が強いサイトでは HTTP エラーになる場合があります。
- サイト独自のHTML構造に対応したい場合は、`recipe_extractor.py` のセレクタを追加してください。

## ライセンス

このアプリは MIT License です。
詳細は `LICENSE` を参照してください。
