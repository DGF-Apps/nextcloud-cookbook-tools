#!/usr/bin/env python3
"""Desktop UI for reviewing and editing extracted recipes before saving."""

from __future__ import annotations

import io
import json
import threading
import tkinter as tk
from pathlib import Path
from urllib.parse import urlparse, unquote
from tkinter import filedialog, messagebox, ttk
from typing import Any

import requests

try:
  from PIL import Image, ImageOps, ImageTk
except ModuleNotFoundError:
  Image = None
  ImageOps = None
  ImageTk = None

try:
  from playwright.sync_api import sync_playwright
except ModuleNotFoundError:
  sync_playwright = None

from recipe_extractor import (
  extract_recipe,
  extract_recipe_from_html,
  format_ingredient_text,
  sanitize_path_component,
  save_json,
)


class RecipeExtractorUI:
  def __init__(self, root: tk.Tk) -> None:
    self.root = root
    self.root.title("Recipe JSON 生成ツール")
    self.root.geometry("1200x860")

    self.current_recipe: dict[str, Any] | None = None
    self.thumbnail_image = None
    self.is_busy = False

    self.url_var = tk.StringVar()
    self.output_var = tk.StringVar()
    self.timeout_var = tk.StringVar(value="20")
    self.rendered_mode_var = tk.BooleanVar(value=False)
    self.name_var = tk.StringVar()
    self.keywords_var = tk.StringVar()
    self.category_var = tk.StringVar()
    self.recipe_yield_var = tk.StringVar()
    self.image_var = tk.StringVar()
    self.status_var = tk.StringVar(value="1.URL抽出または、更新フォルダの選択で開始してください。")
    self.validation_var = tk.StringVar(value="")
    self.progress_var = tk.StringVar(value="待機中")

    self._build_ui()
    self._set_editing_enabled(False)
    self.rendered_mode_var.trace_add("write", self._on_rendered_mode_changed)

    self.root.bind_all("<Control-z>", self._on_undo_shortcut)
    self.root.bind_all("<Control-y>", self._on_redo_shortcut)

  def _build_ui(self) -> None:
    outer = ttk.Frame(self.root, padding=14)
    outer.pack(fill="both", expand=True)

    top = ttk.LabelFrame(outer, text="取得設定", padding=12)
    top.pack(fill="x")
    ttk.Label(
      top,
      text="1.URL抽出または、更新フォルダの選択  ->  2.内容を確認・修正  ->  3.保存",
      foreground="#1f3a63",
    ).grid(row=0, column=0, columnspan=4, sticky="w", pady=(0, 8))
    ttk.Label(top, text="レシピURL").grid(row=1, column=0, sticky="w")
    ttk.Entry(top, textvariable=self.url_var).grid(row=2, column=0, columnspan=3, sticky="ew", pady=(2, 10))
    self.open_folder_button = ttk.Button(top, text="保存フォルダを開く", command=self._open_saved_folder)
    self.open_folder_button.grid(row=2, column=3, sticky="ew", padx=(8, 0), pady=(2, 10))
    ttk.Label(top, text="保存先（任意。空欄なら現在フォルダ）").grid(row=3, column=0, sticky="w")
    ttk.Entry(top, textvariable=self.output_var).grid(row=4, column=0, columnspan=2, sticky="ew", pady=(2, 0))
    ttk.Button(top, text="参照", command=self._browse_output).grid(row=4, column=2, padx=8, sticky="w")
    ttk.Label(top, text="タイムアウト秒").grid(row=3, column=3, sticky="w")
    ttk.Entry(top, textvariable=self.timeout_var, width=8).grid(row=4, column=3, sticky="ew", pady=(2, 0))
    rendered_row = ttk.Frame(top)
    rendered_row.grid(row=5, column=0, columnspan=4, sticky="ew", pady=(8, 0))
    ttk.Checkbutton(
      rendered_row,
      text="ブラウザ描画後DOMモード（JS描画サイト向け）",
      variable=self.rendered_mode_var,
    ).pack(side="left")
    ttk.Button(rendered_row, text="使い方", command=self._show_rendered_mode_help).pack(side="left", padx=(8, 0))
    top.columnconfigure(0, weight=1)
    top.columnconfigure(1, weight=1)

    actions = ttk.Frame(outer)
    actions.pack(fill="x", pady=(10, 10))
    self.extract_button = ttk.Button(actions, text="1) 抽出", command=self._start_extract)
    self.extract_button.pack(side="left")
    self.preview_button = ttk.Button(actions, text="2) JSONプレビュー更新", command=self._refresh_preview)
    self.preview_button.pack(side="left", padx=8)
    self.save_button = ttk.Button(actions, text="3) 保存", command=self._save_current_recipe)
    self.save_button.pack(side="left")
    self.undo_button = ttk.Button(actions, text="元に戻す", command=self._undo)
    self.undo_button.pack(side="left", padx=(12, 0))
    self.redo_button = ttk.Button(actions, text="やり直し", command=self._redo)
    self.redo_button.pack(side="left", padx=8)
    self.copy_button = ttk.Button(actions, text="結果をコピー", command=self._copy_result)
    self.copy_button.pack(side="left", padx=8)

    progress_row = ttk.Frame(outer)
    progress_row.pack(fill="x", pady=(0, 10))
    ttk.Label(progress_row, textvariable=self.progress_var).pack(side="left")
    self.progress_bar = ttk.Progressbar(progress_row, mode="indeterminate")
    self.progress_bar.pack(side="left", fill="x", expand=True, padx=(10, 0))

    ttk.Label(outer, textvariable=self.status_var, foreground="#234d20").pack(anchor="w", pady=(0, 6))
    ttk.Label(outer, textvariable=self.validation_var, foreground="#9f2f2f").pack(anchor="w", pady=(0, 10))

    content = ttk.PanedWindow(outer, orient="horizontal")
    content.pack(fill="both", expand=True)

    left = ttk.Frame(content, padding=(0, 0, 10, 0))
    right = ttk.Frame(content)
    content.add(left, weight=3)
    content.add(right, weight=2)

    editor = ttk.LabelFrame(left, text="確認・修正", padding=12)
    editor.pack(fill="both", expand=True)
    ttk.Label(editor, text="レシピ名").grid(row=0, column=0, sticky="w")
    ttk.Entry(editor, textvariable=self.name_var).grid(row=1, column=0, sticky="ew", pady=(2, 10))

    meta_row = ttk.Frame(editor)
    meta_row.grid(row=2, column=0, sticky="ew", pady=(0, 10))
    meta_row.columnconfigure(0, weight=1)
    meta_row.columnconfigure(1, weight=1)
    ttk.Label(meta_row, text="キーワード（カンマ区切り）").grid(row=0, column=0, sticky="w")
    ttk.Label(meta_row, text="カテゴリ").grid(row=0, column=1, sticky="w", padx=(8, 0))
    ttk.Entry(meta_row, textvariable=self.keywords_var).grid(row=1, column=0, sticky="ew", pady=(2, 0))
    ttk.Entry(meta_row, textvariable=self.category_var).grid(row=1, column=1, sticky="ew", padx=(8, 0), pady=(2, 0))

    yield_row = ttk.Frame(editor)
    yield_row.grid(row=3, column=0, sticky="ew", pady=(0, 10))
    yield_row.columnconfigure(1, weight=1)
    ttk.Label(yield_row, text="全体の分量（recipeYield）").grid(row=0, column=0, sticky="w")
    ttk.Entry(yield_row, textvariable=self.recipe_yield_var).grid(row=0, column=1, sticky="ew", padx=(8, 0))

    ttk.Label(editor, text="説明").grid(row=4, column=0, sticky="w")
    self.description_text = tk.Text(editor, height=4, wrap="word", undo=True, autoseparators=True)
    self.description_text.grid(row=5, column=0, sticky="nsew", pady=(2, 10))

    ingredient_header = ttk.Frame(editor)
    ingredient_header.grid(row=6, column=0, sticky="ew")
    ingredient_header.columnconfigure(0, weight=1)
    ttk.Label(ingredient_header, text="材料（1行1件）").grid(row=0, column=0, sticky="w")
    self.normalize_ingredients_button = ttk.Button(
      ingredient_header,
      text="分量・単位を先頭に整形",
      command=self._normalize_ingredients,
    )
    self.normalize_ingredients_button.grid(row=0, column=1, sticky="e")
    self.ingredients_text = tk.Text(editor, height=14, wrap="word", undo=True, autoseparators=True)
    self.ingredients_text.grid(row=7, column=0, sticky="nsew", pady=(2, 10))

    ttk.Label(editor, text="手順（1行1件）").grid(row=8, column=0, sticky="w")
    self.instructions_text = tk.Text(editor, height=14, wrap="word", undo=True, autoseparators=True)
    self.instructions_text.grid(row=9, column=0, sticky="nsew")
    editor.columnconfigure(0, weight=1)
    editor.rowconfigure(5, weight=1)
    editor.rowconfigure(7, weight=2)
    editor.rowconfigure(9, weight=2)

    side = ttk.LabelFrame(right, text="サムネイルとJSON", padding=12)
    side.pack(fill="both", expand=True)
    ttk.Label(side, text="画像URL またはPC内パス").pack(anchor="w")
    image_row = ttk.Frame(side)
    image_row.pack(fill="x", pady=(2, 10))
    ttk.Entry(image_row, textvariable=self.image_var).pack(side="left", fill="x", expand=True)
    self.thumbnail_button = ttk.Button(image_row, text="更新", command=self._refresh_thumbnail)
    self.thumbnail_button.pack(side="left", padx=(8, 0))
    self.image_file_button = ttk.Button(image_row, text="ファイル選択", command=self._browse_image_file)
    self.image_file_button.pack(side="left", padx=(8, 0))
    self.thumbnail_label = ttk.Label(side, text="サムネイル未取得", anchor="center", relief="solid")
    self.thumbnail_label.pack(fill="x", ipady=12)
    ttk.Label(side, text="生成JSON（保存前プレビュー）").pack(anchor="w", pady=(12, 0))
    self.result_text = tk.Text(side, wrap="none", height=24, undo=True, autoseparators=True)
    self.result_text.pack(fill="both", expand=True, pady=(2, 0))

  def _browse_output(self) -> None:
    path = filedialog.askdirectory(title="保存先フォルダを選択")
    if path:
      self.output_var.set(path)

  def _open_saved_folder(self) -> None:
    if self.is_busy:
      return
    folder = filedialog.askdirectory(title="編集する保存フォルダを選択（recipe.json があるフォルダ）")
    if not folder:
      return

    recipe_dir = Path(folder)
    recipe_file = recipe_dir / "recipe.json"
    if not recipe_file.exists():
      messagebox.showwarning("読み込みエラー", f"recipe.json が見つかりません:\n{recipe_file}")
      return

    try:
      data = json.loads(recipe_file.read_text(encoding="utf-8"))
    except Exception as exc:
      messagebox.showerror("読み込みエラー", f"recipe.json を読み込めませんでした:\n{exc}")
      return

    full_image_path = recipe_dir / "full.jpg"
    if full_image_path.exists() and full_image_path.is_file():
      data["image"] = str(full_image_path)
      data["imageUrl"] = str(full_image_path)

    self.output_var.set(str(recipe_dir.parent))
    self._load_recipe(data)
    self.status_var.set(f"既存フォルダを読み込みました: {recipe_dir}")
    self.validation_var.set("")

  def _resolve_ui_output_path(self, recipe_name: str) -> Path:
    base_dir = Path(self.output_var.get().strip()) if self.output_var.get().strip() else Path.cwd()
    return base_dir / sanitize_path_component(recipe_name) / "recipe.json"

  def _show_rendered_mode_help(self) -> None:
    messagebox.showinfo(
      "ブラウザ描画後DOMモードの使い方",
      "1. 『ブラウザ描画後DOMモード』にチェックを入れる\n"
      "2. URLを入力して『1) 抽出』を押す\n"
      "3. 抽出後に内容を確認して『3) 保存』\n\n"
      "初回のみ必要な準備:\n"
      "- python -m pip install playwright\n"
      "- playwright install chromium"
    )

  def _on_rendered_mode_changed(self, *_args: Any) -> None:
    if self.rendered_mode_var.get():
      self.status_var.set("描画後DOMモードON: JS描画ページ向けに抽出します。")
    else:
      self.status_var.set("通常モードON: まずはこちらで抽出します。")

  def _set_busy(self, busy: bool, message: str = "") -> None:
    self.is_busy = busy
    if busy:
      self.extract_button.configure(state="disabled")
      self.open_folder_button.configure(state="disabled")
      self.save_button.configure(state="disabled")
      self.preview_button.configure(state="disabled")
      self.progress_bar.start(10)
      self.progress_var.set(message or "処理中...")
    else:
      self.extract_button.configure(state="normal")
      self.open_folder_button.configure(state="normal")
      self.progress_bar.stop()
      self.progress_var.set(message or "待機中")
      self._set_editing_enabled(self.current_recipe is not None)

  def _start_extract(self) -> None:
    if self.is_busy:
      return
    url = self.url_var.get().strip()
    if not url:
      messagebox.showwarning("入力エラー", "URLを入力してください。")
      return
    try:
      timeout = int(self.timeout_var.get().strip())
    except ValueError:
      messagebox.showwarning("入力エラー", "タイムアウト秒は整数で入力してください。")
      return

    self.status_var.set("抽出中です... 少し待ってください。")
    self.validation_var.set("")
    self._set_busy(True, "抽出中...")
    threading.Thread(target=self._extract_worker, args=(url, timeout), daemon=True).start()

  def _set_editing_enabled(self, enabled: bool) -> None:
    state = "normal" if enabled and not self.is_busy else "disabled"
    self.preview_button.configure(state=state)
    self.save_button.configure(state=state)
    self.copy_button.configure(state=state)
    self.thumbnail_button.configure(state=state)
    self.image_file_button.configure(state=state)
    self.undo_button.configure(state=state)
    self.redo_button.configure(state=state)
    self.normalize_ingredients_button.configure(state=state)

  def _normalize_ingredients(self) -> None:
    raw_lines = self.ingredients_text.get("1.0", tk.END).splitlines()
    normalized_lines: list[str] = []
    for line in raw_lines:
      stripped = line.strip()
      if not stripped:
        continue
      normalized_lines.append(format_ingredient_text(stripped))

    self._set_text(self.ingredients_text, "\n".join(normalized_lines))
    self.status_var.set("材料の分量・単位を先頭に整形しました。")
    self._refresh_preview()

  def _browse_image_file(self) -> None:
    if self.is_busy:
      return

    path = filedialog.askopenfilename(
      title="サムネ画像を選択",
      filetypes=[
        ("Image files", "*.jpg *.jpeg *.png *.webp *.gif *.bmp"),
        ("All files", "*.*"),
      ],
    )
    if not path:
      return

    self.image_var.set(path)
    self._refresh_thumbnail()

  def _extract_with_rendered_dom(self, url: str, timeout: int) -> dict[str, Any]:
    if sync_playwright is None:
      raise RuntimeError(
        "描画後DOMモードを使うには Playwright が必要です。"
        " `python -m pip install playwright` と `playwright install chromium` を実行してください。"
      )

    with sync_playwright() as p:
      browser = p.chromium.launch(headless=True)
      page = browser.new_page()
      page.goto(url, wait_until="domcontentloaded", timeout=timeout * 1000)
      try:
        page.wait_for_load_state("networkidle", timeout=timeout * 1000)
      except Exception:
        pass
      html = page.content()
      final_url = page.url
      browser.close()

    return extract_recipe_from_html(html, source_url=final_url)

  def _extract_worker(self, url: str, timeout: int) -> None:
    try:
      if self.rendered_mode_var.get():
        recipe = self._extract_with_rendered_dom(url, timeout)
      else:
        recipe = extract_recipe(url, timeout=timeout)
      self.root.after(0, lambda data=recipe: self._load_recipe(data))
    except Exception as exc:
      error_message = str(exc)
      self.root.after(0, lambda msg=error_message: self._on_error(msg))

  def _load_recipe(self, recipe: dict[str, Any]) -> None:
    self.current_recipe = recipe
    self.name_var.set(str(recipe.get("name", "")))
    raw_keywords = recipe.get("keywords", "")
    if isinstance(raw_keywords, list):
      self.keywords_var.set(", ".join(str(item).strip() for item in raw_keywords if str(item).strip()))
    else:
      self.keywords_var.set(str(raw_keywords))
    self.category_var.set(str(recipe.get("recipeCategory", "")))
    self.recipe_yield_var.set(str(recipe.get("recipeYield", "")))
    self.image_var.set(str(recipe.get("image", "")))
    self._set_text(self.description_text, str(recipe.get("description", "")))
    self._set_text(self.ingredients_text, "\n".join(recipe.get("recipeIngredient", [])))
    self._set_text(self.instructions_text, "\n".join(recipe.get("recipeInstructions", [])))
    self._refresh_preview()
    self._refresh_thumbnail()
    self._set_busy(False, "抽出完了")
    if not recipe.get("recipeIngredient") and not recipe.get("recipeInstructions"):
      self.validation_var.set(
        "自動抽出で材料/手順を取得できませんでした。"
        " 『ブラウザ描画後DOMモード』をONにして再抽出するか、手入力してください。"
      )
    self.status_var.set("抽出しました。内容を確認・修正してから保存してください。")

  def _set_text(self, widget: tk.Text, value: str) -> None:
    widget.delete("1.0", tk.END)
    widget.insert("1.0", value)

  def _split_lines(self, widget: tk.Text) -> list[str]:
    content = widget.get("1.0", tk.END)
    return [line.strip() for line in content.splitlines() if line.strip()]

  def _parse_recipe_yield_value(self) -> Any:
    raw_value = self.recipe_yield_var.get().strip()
    if not raw_value:
      return ""
    if raw_value.isdigit():
      return int(raw_value)
    return raw_value

  def _collect_recipe_from_form(self) -> dict[str, Any]:
    if self.current_recipe is None:
      raise ValueError("先に抽出してください。")
    recipe = dict(self.current_recipe)
    recipe["name"] = self.name_var.get().strip() or "Untitled Recipe"
    recipe["keywords"] = self.keywords_var.get().strip()
    recipe["recipeCategory"] = self.category_var.get().strip()
    recipe["recipeYield"] = self._parse_recipe_yield_value()
    recipe["description"] = self.description_text.get("1.0", tk.END).strip()
    recipe["recipeIngredient"] = self._split_lines(self.ingredients_text)
    recipe["recipeInstructions"] = self._split_lines(self.instructions_text)
    image_url = self.image_var.get().strip()
    recipe["image"] = image_url
    recipe["imageUrl"] = image_url
    recipe["printImage"] = bool(image_url)
    return recipe

  def _refresh_preview(self) -> None:
    try:
      recipe = self._collect_recipe_from_form()
    except ValueError as exc:
      self._set_text(self.result_text, str(exc))
      return
    self._render_preview(recipe)

  def _render_preview(self, recipe: dict[str, Any]) -> tuple[bool, str]:
    preview = json.dumps(recipe, ensure_ascii=False, indent=2)
    self._set_text(self.result_text, preview)
    ingredient_count = len(recipe.get("recipeIngredient", []))
    instruction_count = len(recipe.get("recipeInstructions", []))
    valid, message = self._validate_recipe(recipe)
    self.validation_var.set("" if valid else f"保存前チェック: {message}")
    self.status_var.set(
      f"確認中: 材料 {ingredient_count} 件 / 手順 {instruction_count} 件。必要なら修正して保存してください。"
    )
    return valid, message

  def _validate_recipe(self, recipe: dict[str, Any]) -> tuple[bool, str]:
    if not str(recipe.get("name") or "").strip():
      return False, "レシピ名が空です。"
    if not recipe.get("recipeIngredient"):
      return False, "材料が空です。"
    if not recipe.get("recipeInstructions"):
      return False, "手順が空です。"
    return True, ""

  def _refresh_thumbnail(self) -> None:
    image_url = self.image_var.get().strip()
    if not image_url:
      self.thumbnail_image = None
      self.thumbnail_label.configure(image="", text="画像URLがありません")
      return
    if Image is None or ImageTk is None:
      self.thumbnail_label.configure(image="", text="Pillow 未導入のため画像プレビュー不可")
      return
    self.thumbnail_label.configure(image="", text="サムネイル取得中...")
    threading.Thread(target=self._thumbnail_worker, args=(image_url,), daemon=True).start()

  def _download_image(self, image_url: str) -> Any:
    if Image is None:
      raise RuntimeError("Pillow が必要です。")

    parsed = urlparse(image_url)
    is_web_url = parsed.scheme in ("http", "https")

    if is_web_url:
      response = requests.get(image_url, timeout=20, headers={"User-Agent": "Mozilla/5.0"})
      response.raise_for_status()
      image = Image.open(io.BytesIO(response.content))
    else:
      local_path_raw = image_url
      if parsed.scheme == "file":
        local_path_raw = unquote(parsed.path)
        if local_path_raw.startswith("/") and len(local_path_raw) > 2 and local_path_raw[2] == ":":
          local_path_raw = local_path_raw[1:]

      local_path = Path(local_path_raw).expanduser()
      if not local_path.is_absolute():
        local_path = Path.cwd() / local_path
      if not local_path.exists() or not local_path.is_file():
        raise FileNotFoundError(f"画像ファイルが見つかりません: {local_path}")
      image = Image.open(local_path)

    if image.mode not in ("RGB", "L"):
      image = image.convert("RGB")
    elif image.mode == "L":
      image = image.convert("RGB")
    return image

  def _save_recipe_images(self, recipe: dict[str, Any], recipe_dir: Path) -> None:
    image_url = str(recipe.get("image") or "").strip()
    if not image_url:
      return
    if Image is None or ImageOps is None:
      raise RuntimeError("Pillow が必要なため画像保存できません。")

    source_image = self._download_image(image_url)
    image_specs = [
      ("full.jpg", 920),
      ("thumb.jpg", 256),
      ("thumb16.jpg", 16),
    ]
    for filename, size in image_specs:
      fitted = ImageOps.fit(source_image.copy(), (size, size), method=Image.Resampling.LANCZOS)
      fitted.save(recipe_dir / filename, format="JPEG", quality=92)

  def _thumbnail_worker(self, image_url: str) -> None:
    try:
      image = self._download_image(image_url)
      image.thumbnail((340, 260))
      self.root.after(0, lambda data=image.copy(): self._set_thumbnail(data))
    except Exception as exc:
      error_message = f"サムネイル取得失敗: {exc}"
      self.root.after(0, lambda msg=error_message: self.thumbnail_label.configure(image="", text=msg))

  def _set_thumbnail(self, image: Any) -> None:
    tk_image = ImageTk.PhotoImage(image)
    self.thumbnail_image = tk_image
    self.thumbnail_label.configure(image=tk_image, text="")

  def _save_current_recipe(self) -> None:
    if self.is_busy:
      return
    try:
      recipe = self._collect_recipe_from_form()
    except ValueError as exc:
      messagebox.showwarning("保存エラー", str(exc))
      return

    valid, message = self._render_preview(recipe)
    if not valid:
      messagebox.showwarning("保存エラー", message)
      self.validation_var.set(f"保存前チェック: {message}")
      return

    self._set_busy(True, "保存中...")
    threading.Thread(target=self._save_worker, args=(recipe,), daemon=True).start()

  def _save_worker(self, recipe: dict[str, Any]) -> None:
    try:
      output_path = self._resolve_ui_output_path(recipe["name"])
      save_json(recipe, output_path)
      self._save_recipe_images(recipe, output_path.parent)
      self.root.after(0, lambda p=str(output_path), r=recipe: self._on_save_success(p, r))
    except Exception as exc:
      error_message = str(exc)
      self.root.after(0, lambda msg=error_message: self._on_save_error(msg))

  def _on_save_success(self, output_path: str, recipe: dict[str, Any]) -> None:
    self.current_recipe = recipe
    self._refresh_preview()
    self._set_busy(False, "保存完了")
    self.status_var.set(f"保存しました: {output_path}")
    messagebox.showinfo("保存完了", f"保存しました\n{output_path}\n\nフォルダ内に recipe.json と画像3種を保存しています。")

  def _on_save_error(self, message: str) -> None:
    self._set_busy(False, "保存失敗")
    messagebox.showerror("保存エラー", message)
    self.status_var.set("保存に失敗しました。")

  def _on_error(self, message: str) -> None:
    self._set_busy(False, "抽出失敗")
    self.status_var.set("抽出に失敗しました。")
    messagebox.showerror("抽出エラー", message)

  def _copy_result(self) -> None:
    content = self.result_text.get("1.0", tk.END).strip()
    if not content:
      messagebox.showinfo("コピー", "コピーする結果がありません。")
      return
    self.root.clipboard_clear()
    self.root.clipboard_append(content)
    self.status_var.set("JSONをクリップボードにコピーしました。")

  def _focused_widget(self) -> Any:
    return self.root.focus_get()

  def _undo(self) -> None:
    widget = self._focused_widget()
    if widget is None:
      return
    try:
      widget.event_generate("<<Undo>>")
    except Exception:
      pass

  def _redo(self) -> None:
    widget = self._focused_widget()
    if widget is None:
      return
    try:
      widget.event_generate("<<Redo>>")
    except Exception:
      pass

  def _on_undo_shortcut(self, _event: Any) -> str:
    self._undo()
    return "break"

  def _on_redo_shortcut(self, _event: Any) -> str:
    self._redo()
    return "break"


def main() -> None:
  root = tk.Tk()
  RecipeExtractorUI(root)
  root.mainloop()


if __name__ == "__main__":
  main()
