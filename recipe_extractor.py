#!/usr/bin/env python3
"""Extract recipe data from a webpage and save a JSON file compatible with recipe.json.

Usage:
  python recipe_extractor.py <url> [-o output.json]
"""

from __future__ import annotations

import argparse
import hashlib
import json
import re
import sys
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

try:
    import requests
except ModuleNotFoundError:
    requests = None

try:
    from bs4 import BeautifulSoup
except ModuleNotFoundError:
    BeautifulSoup = None

USER_AGENT = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
    "AppleWebKit/537.36 (KHTML, like Gecko) "
    "Chrome/126.0.0.0 Safari/537.36"
)


def ensure_dependencies() -> None:
    missing: list[str] = []
    if requests is None:
        missing.append("requests")
    if BeautifulSoup is None:
        missing.append("beautifulsoup4")

    if missing:
        modules = ", ".join(missing)
        raise ModuleNotFoundError(
            f"Required module(s) are missing: {modules}. "
            "Run: python -m pip install -r requirements.txt"
        )


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Extract a Recipe JSON-LD like payload from a webpage URL."
    )
    parser.add_argument("url", help="Target recipe page URL")
    parser.add_argument(
        "-o",
        "--output",
        help="Output JSON path (default: ./recipe_<id>.json)",
    )
    parser.add_argument(
        "--timeout",
        type=int,
        default=20,
        help="HTTP timeout seconds (default: 20)",
    )
    return parser.parse_args()


def fetch_page(url: str, timeout: int) -> str:
    response = requests.get(
        url,
        timeout=timeout,
        headers={"User-Agent": USER_AGENT, "Accept-Language": "ja,en-US;q=0.9,en;q=0.8"},
    )

    # Vermicular has path variations; try a compatible path when old endpoint returns 404.
    if response.status_code == 404 and "my.vermicular.jp/recipe/detail/" in url:
        alt_url = url.replace("/recipe/detail/", "/recipes/detail/")
        alt_response = requests.get(
            alt_url,
            timeout=timeout,
            headers={"User-Agent": USER_AGENT, "Accept-Language": "ja,en-US;q=0.9,en;q=0.8"},
        )
        if alt_response.status_code < 400:
            response = alt_response

    if not response.encoding or response.encoding.lower() == "iso-8859-1":
        response.encoding = response.apparent_encoding

    response.raise_for_status()
    return response.text


def safe_load_json(raw: str) -> Any | None:
    raw = raw.strip()
    if not raw:
        return None

    try:
        return json.loads(raw)
    except json.JSONDecodeError:
        pass

    cleaned = re.sub(r"^\s*<!--|-->\s*$", "", raw)
    cleaned = re.sub(r",\s*([}\]])", r"\1", cleaned)
    try:
        return json.loads(cleaned)
    except json.JSONDecodeError:
        return None


def to_list(value: Any) -> list[Any]:
    if value is None:
        return []
    if isinstance(value, list):
        return value
    return [value]


def pick_first_url(value: Any) -> str | None:
    if isinstance(value, str):
        return value
    if isinstance(value, dict):
        for key in ("url", "contentUrl", "thumbnailUrl"):
            if isinstance(value.get(key), str):
                return value[key]
    if isinstance(value, list):
        for item in value:
            picked = pick_first_url(item)
            if picked:
                return picked
    return None


def normalize_instructions(value: Any) -> list[str]:
    lines: list[str] = []

    for item in to_list(value):
        if isinstance(item, str):
            text = item.strip()
            if text:
                lines.append(text)
            continue

        if isinstance(item, dict):
            if item.get("@type") == "HowToSection":
                lines.extend(normalize_instructions(item.get("itemListElement")))
                continue

            text = item.get("text") or item.get("name")
            if isinstance(text, str) and text.strip():
                lines.append(text.strip())

    return lines


def format_ingredient_text(text: str) -> str:
    t = text.replace("\u3000", " ")
    t = t.replace("（", "(").replace("）", ")")
    t = re.sub(r"\s+", " ", t).strip()

    # Convert dotted/colon-separated lines, e.g. "大根…半本" -> "半本 大根".
    sep_match = re.match(r"^(?P<name>.+?)\s*(?:[…‥\.・]+|[:：])\s*(?P<amount>.+)$", t)
    if sep_match:
        name = sep_match.group("name").strip()
        amount = sep_match.group("amount").strip()
        if name and amount and re.match(r"^(?:\d+(?:/\d+)?(?:\.\d+)?|半|少々|適量)", amount):
            return f"{amount} {name}"

    # Prefer explicit gram/ml amount in parentheses, e.g. "... (400g)".
    paren_amount = re.search(r"\((\d+(?:\.\d+)?\s*[a-zA-Z]+)\)", t)
    if paren_amount:
        amount = re.sub(r"\s+", "", paren_amount.group(1))
        name = re.sub(r"\([^)]*\)", "", t).strip()
        name = re.sub(
            r"\s*\d+(?:/\d+)?(?:\.\d+)?\s*(?:個分|個|枚|本|袋|束|杯|どんぶり|カップ)\s*$",
            "",
            name,
        ).strip()
        name = re.sub(r"\s*(?:どんぶり|カップ|cup)\s*$", "", name, flags=re.IGNORECASE).strip()
        name = re.sub(r"\b(?:どんぶり\s*\d+\s*杯?)$", "", name).strip()
        if name:
            return f"{amount} {name}"

    # Convert "砂糖 小さじ1/3" -> "1/3 小さじ 砂糖".
    m = re.match(
        r"^(?P<name>.+?)\s+(?P<unit>小さじ|大さじ|カップ|cup|tsp|tbsp)\s*(?P<qty>\d+(?:/\d+)?(?:\.\d+)?)$",
        t,
        flags=re.IGNORECASE,
    )
    if m:
        qty = m.group("qty")
        unit = m.group("unit")
        name = m.group("name").strip()
        return f"{qty} {unit} {name}".strip()

    # Convert "ほうれん草 1/2袋(100g)" style when parentheses are absent.
    m = re.match(
        r"^(?P<name>.+?)\s+(?P<qty>\d+(?:/\d+)?(?:\.\d+)?|半)\s*(?P<unit>[a-zA-Z]+|個|枚|本|袋|束|杯|cm角|cm)$",
        t,
    )
    if m:
        qty = m.group("qty")
        unit = m.group("unit")
        name = m.group("name").strip()
        if re.fullmatch(r"[a-zA-Z]+", unit):
            return f"{qty}{unit} {name}"
        return f"{qty} {unit} {name}"

    # Convert patterns like "食パン 1スライス" or "バナナ 1/2本分".
    m = re.match(
        r"^(?P<name>.+?)\s+(?P<qty>\d+(?:/\d+)?(?:\.\d+)?|半)\s*(?P<unit>スライス|本分|本|袋|束|枚|個|個分|切れ|かけ|片|缶|パック|玉)$",
        t,
    )
    if m:
        qty = m.group("qty")
        unit = m.group("unit")
        name = m.group("name").strip()
        return f"{qty}{unit} {name}"

    # Ensure a half-width space between numeric quantity and following text.
    t = re.sub(r"(\d+(?:/\d+)?(?:\.\d+)?)(?=[^\s0-9a-zA-Z./])", r"\1 ", t)
    t = re.sub(r"\s+", " ", t).strip()
    return t


def normalize_ingredients(value: Any) -> list[str]:
    out: list[str] = []
    for item in to_list(value):
        if isinstance(item, str):
            text = format_ingredient_text(item)
            if text:
                out.append(text)
        elif isinstance(item, dict):
            name = item.get("name")
            if isinstance(name, str) and name.strip():
                out.append(format_ingredient_text(name))
    return out


def is_recipe_like(obj: dict[str, Any]) -> bool:
    recipe_type = obj.get("@type")
    type_list = [recipe_type] if isinstance(recipe_type, str) else to_list(recipe_type)
    if any(str(t).lower() == "recipe" for t in type_list):
        return True
    return "recipeIngredient" in obj or "recipeInstructions" in obj


def flatten_jsonld(data: Any) -> list[dict[str, Any]]:
    found: list[dict[str, Any]] = []

    if isinstance(data, dict):
        if "@graph" in data and isinstance(data["@graph"], list):
            for node in data["@graph"]:
                if isinstance(node, dict):
                    found.append(node)
        found.append(data)

    if isinstance(data, list):
        for item in data:
            found.extend(flatten_jsonld(item))

    return found


def extract_recipe_from_jsonld(soup: BeautifulSoup) -> dict[str, Any] | None:
    candidates: list[dict[str, Any]] = []

    for script in soup.find_all("script", attrs={"type": re.compile("application/ld\\+json", re.I)}):
        payload = safe_load_json(script.get_text("\n", strip=True))
        if payload is None:
            continue

        for node in flatten_jsonld(payload):
            if is_recipe_like(node):
                candidates.append(node)

    if not candidates:
        return None

    def score(node: dict[str, Any]) -> int:
        points = 0
        for key in (
            "name",
            "description",
            "recipeIngredient",
            "recipeInstructions",
            "image",
            "nutrition",
            "recipeYield",
            "totalTime",
        ):
            if node.get(key):
                points += 2
        points += len(node.keys())
        return points

    return max(candidates, key=score)


def extract_text_by_selectors(soup: BeautifulSoup, selectors: list[str]) -> str | None:
    for selector in selectors:
        node = soup.select_one(selector)
        if node:
            text = node.get_text(" ", strip=True)
            if text:
                return text
    return None


def extract_list_by_selectors(soup: BeautifulSoup, selectors: list[str]) -> list[str]:
    for selector in selectors:
        nodes = soup.select(selector)
        values = [n.get_text(" ", strip=True) for n in nodes]
        values = [v for v in values if v]
        if values:
            return values
    return []


def parse_recipe_from_body_text(body_text: str) -> tuple[list[str], list[str]]:
    lines = [re.sub(r"\s+", " ", x).strip() for x in body_text.splitlines()]
    lines = [x for x in lines if x]

    ingredients: list[str] = []
    instructions: list[str] = []

    marker_material = re.compile(r"^(?:[◇◆]\s*)?材料")
    marker_instruction = re.compile(r"^(?:[◇◆]\s*)?(?:作り方|手順|工程)")
    marker_section = re.compile(r"^[◇◆]\s*")
    bullet = re.compile(r"^[・●◯○]\s*")
    related = re.compile(r"(カテゴリ|関連記事|最新レシピ)")

    in_material = False
    in_instruction = False

    for line in lines:
        if marker_material.search(line):
            in_material = True
            in_instruction = False
            continue

        if marker_instruction.search(line):
            in_instruction = True
            in_material = False
            continue

        if marker_section.search(line):
            # Keep subsection headers in material block (e.g. "◆ 台湾ミンチ") but do not emit.
            if in_material:
                continue

        if related.search(line):
            continue

        if in_material:
            if bullet.match(line):
                item = bullet.sub("", line).strip()
                if item:
                    if not re.search(r"[。．]", item):
                        ingredients.append(format_ingredient_text(item))
                continue

            if re.search(r"\d", line) and re.search(r"(g|ml|小さじ|大さじ|個|本|枚|袋|束|杯)", line):
                if not re.search(r"[。．]", line):
                    ingredients.append(format_ingredient_text(line))
                continue

            # Narrative line likely means material block ended.
            if len(ingredients) >= 2 and re.search(r"[。．]", line):
                in_material = False

        if in_instruction:
            if bullet.match(line):
                step = bullet.sub("", line).strip()
                if step:
                    instructions.append(step)
            elif len(line) >= 8 and re.search(r"[。．]", line):
                instructions.append(line)

    if not instructions:
        # Fallback for blogs that do not label steps explicitly.
        for line in lines:
            if bullet.match(line):
                continue
            if marker_material.search(line) or marker_section.search(line):
                continue
            if related.search(line):
                continue
            if len(line) >= 10 and re.search(r"[。．]", line):
                instructions.append(line)

    return ingredients, instructions


def fallback_extract_from_html(soup: BeautifulSoup, url: str) -> dict[str, Any]:
    title = extract_text_by_selectors(
        soup,
        [
            ".entry h2",
            ".entry_title",
            "meta[property='og:title']",
            "meta[name='twitter:title']",
            "h1",
            "title",
        ],
    )

    if title and title.startswith("<"):
        title = None

    if not title:
        node = soup.find("meta", attrs={"property": "og:title"})
        if node and node.get("content"):
            title = str(node["content"]).strip()

    description = None
    for name, key in (("description", "name"), ("og:description", "property")):
        node = soup.find("meta", attrs={key: name})
        if node and node.get("content"):
            description = str(node["content"]).strip()
            break

    ingredient_selectors = [
        "[itemprop='recipeIngredient']",
        ".ingredient li",
        ".ingredients li",
        "[class*='ingredient'] li",
    ]
    instruction_selectors = [
        "[itemprop='recipeInstructions']",
        ".instruction li",
        ".instructions li",
        "[class*='instruction'] li",
        "[class*='step'] li",
    ]

    ingredients = extract_list_by_selectors(soup, ingredient_selectors)
    instructions = extract_list_by_selectors(soup, instruction_selectors)

    if not ingredients or not instructions:
        body = soup.select_one(".entry_body") or soup.select_one("#entry_body")
        if body:
            text_ingredients, text_instructions = parse_recipe_from_body_text(
                body.get_text("\n", strip=True)
            )
            if not ingredients:
                ingredients = text_ingredients
            if not instructions:
                instructions = text_instructions

    image = None
    image_node = soup.find("meta", attrs={"property": "og:image"})
    if image_node and image_node.get("content"):
        image = str(image_node["content"]).strip()

    return {
        "@context": "http://schema.org",
        "@type": "Recipe",
        "name": title or "Untitled Recipe",
        "description": description or "",
        "recipeIngredient": ingredients,
        "recipeInstructions": instructions,
        "image": image or "",
        "mainEntityOfPage": {"@type": "WebPage", "@id": url},
    }


def normalize_recipe(recipe: dict[str, Any], source_url: str) -> dict[str, Any]:
    normalized = dict(recipe)

    normalized["@context"] = normalized.get("@context", "http://schema.org")
    normalized["@type"] = "Recipe"

    if "name" not in normalized or not str(normalized.get("name", "")).strip():
        normalized["name"] = "Untitled Recipe"

    normalized["recipeIngredient"] = normalize_ingredients(normalized.get("recipeIngredient"))
    normalized["recipeInstructions"] = normalize_instructions(
        normalized.get("recipeInstructions")
    )

    image = pick_first_url(normalized.get("image"))
    if image:
        normalized["image"] = image

    if not normalized.get("mainEntityOfPage"):
        normalized["mainEntityOfPage"] = {"@type": "WebPage", "@id": source_url}

    normalized["url"] = source_url

    if not normalized.get("dateCreated"):
        normalized["dateCreated"] = (
            datetime.now(timezone.utc).replace(microsecond=0).isoformat()
        )

    if not normalized.get("id"):
        normalized["id"] = hashlib.sha1(source_url.encode("utf-8")).hexdigest()[:8]

    if "tool" not in normalized or not isinstance(normalized.get("tool"), list):
        normalized["tool"] = []

    normalized["printImage"] = bool(normalized.get("image"))
    if not normalized.get("imageUrl"):
        normalized["imageUrl"] = str(normalized.get("image", ""))

    return normalized


def extract_recipe_from_html(html: str, source_url: str) -> dict[str, Any]:
    ensure_dependencies()
    soup = BeautifulSoup(html, "lxml")

    recipe = extract_recipe_from_jsonld(soup)
    if recipe is None:
        recipe = fallback_extract_from_html(soup, source_url)
    else:
        has_ingredients = bool(normalize_ingredients(recipe.get("recipeIngredient")))
        has_instructions = bool(normalize_instructions(recipe.get("recipeInstructions")))
        if not (has_ingredients and has_instructions):
            fallback = fallback_extract_from_html(soup, source_url)
            for key in ("name", "description", "image"):
                if not recipe.get(key) and fallback.get(key):
                    recipe[key] = fallback[key]
            if not has_ingredients:
                recipe["recipeIngredient"] = fallback.get("recipeIngredient", [])
            if not has_instructions:
                recipe["recipeInstructions"] = fallback.get("recipeInstructions", [])

    normalized = normalize_recipe(recipe, source_url=source_url)

    return normalized


def extract_recipe(url: str, timeout: int) -> dict[str, Any]:
    ensure_dependencies()
    html = fetch_page(url, timeout=timeout)
    return extract_recipe_from_html(html, source_url=url)


def default_output_path(recipe_name: str) -> Path:
    directory_name = sanitize_path_component(recipe_name)
    return Path.cwd() / directory_name / "recipe.json"


def sanitize_path_component(name: str) -> str:
    value = re.sub(r"[<>:\"/\\|?*]", "_", name)
    value = re.sub(r"\s+", " ", value).strip(" .")
    return value or "untitled-recipe"


def resolve_output_path(recipe_name: str, output_raw: str | None) -> Path:
    if output_raw:
        output_path = Path(output_raw)
        if output_path.suffix.lower() == ".json":
            return output_path
        return output_path / "recipe.json"

    directory_name = sanitize_path_component(recipe_name)
    return Path.cwd() / directory_name / "recipe.json"


def save_json(data: dict[str, Any], output_path: Path) -> None:
    output_path.parent.mkdir(parents=True, exist_ok=True)
    output_path.write_text(
        json.dumps(data, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )


def main() -> int:
    try:
        ensure_dependencies()
    except ModuleNotFoundError as exc:
        print("依存ライブラリが不足しています。")
        print(str(exc))
        print("ヒント: .venv を有効化後に `python -m pip install -r requirements.txt` を実行してください。")
        return 1

    args = parse_args()

    try:
        recipe = extract_recipe(args.url, timeout=args.timeout)
    except requests.HTTPError as exc:
        print(f"HTTP error: {exc}")
        return 1
    except requests.RequestException as exc:
        print(f"Request failed: {exc}")
        return 1
    except Exception as exc:  # pragma: no cover
        print(f"Unexpected error: {exc}")
        return 1

    output = resolve_output_path(recipe["name"], args.output)
    save_json(recipe, output)
    print(f"Saved: {output}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
