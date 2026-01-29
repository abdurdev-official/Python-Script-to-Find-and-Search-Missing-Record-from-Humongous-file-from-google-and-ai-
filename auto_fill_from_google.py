import argparse
import time
from typing import List, Optional

import pandas as pd
import requests
from bs4 import BeautifulSoup


GOOGLE_SEARCH_URL = "https://www.google.com/search"
USER_AGENT = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
    "AppleWebKit/537.36 (KHTML, like Gecko) "
    "Chrome/120.0.0.0 Safari/537.36"
)


def read_table(path: str) -> pd.DataFrame:
    """Read CSV or Excel file into DataFrame based on extension."""
    lower = path.lower()
    if lower.endswith(".csv"):
        df = pd.read_csv(path)
    elif lower.endswith(".xlsx") or lower.endswith(".xls"):
        df = pd.read_excel(path)
    else:
        raise ValueError("Unsupported file type. Use .csv, .xlsx, or .xls")
    return df


def write_table(df: pd.DataFrame, in_path: str, out_path: Optional[str]) -> str:
    """Write DataFrame back to CSV or Excel."""
    if out_path is None:
        if in_path.lower().endswith(".csv"):
            out_path = in_path.replace(".csv", "_filled.csv")
        else:
            out_path = in_path.rsplit(".", 1)[0] + "_filled.xlsx"

    if out_path.lower().endswith(".csv"):
        df.to_csv(out_path, index=False)
    else:
        df.to_excel(out_path, index=False)

    return out_path


def google_search(query: str, pause: float = 5.0) -> str:
    """
    Run a simple Google search and return the combined text of result snippets.

    NOTE: Scraping Google may violate their Terms of Service. Use responsibly.
    """
    params = {"q": query, "hl": "en"}
    headers = {"User-Agent": USER_AGENT}
    resp = requests.get(GOOGLE_SEARCH_URL, params=params, headers=headers, timeout=20)
    time.sleep(pause)  # be polite and avoid rate limits
    resp.raise_for_status()

    soup = BeautifulSoup(resp.text, "html.parser")

    snippets: List[str] = []
    # Google result snippets often live in <div class="BNeawe"> or similar.
    # We keep this generic because Google keeps changing their HTML.
    for div in soup.select("div.BNeawe, div[jsname='yXgmRe']"):
        text = div.get_text(" ", strip=True)
        if text:
            snippets.append(text)

    return " | ".join(snippets)[:4000]  # keep it reasonable


def extract_field_from_text(text: str, field_name: str) -> Optional[str]:
    """
    Very simple heuristic: look for phrases that might contain the field.

    For better quality, you'd implement custom regexes or small rule sets
    per field (e.g. 'department', 'title', 'position').
    """
    if not text:
        return None

    lower = text.lower()
    field = field_name.lower()

    # Example: for department, look for 'department of ...'
    if field in {"department", "dept"}:
        markers = ["department of ", "dept. of ", "department:", "dept:"]
        for m in markers:
            idx = lower.find(m)
            if idx != -1:
                segment = text[idx + len(m) : idx + len(m) + 80]
                # cut at first separator
                for sep in [",", "|", ";", " - ", " -- "]:
                    cut = segment.find(sep)
                    if cut != -1:
                        segment = segment[:cut]
                        break
                return segment.strip()

    # Example: for title / designation (associate professor etc.)
    if field in {"title", "designation", "position", "role", "interests"}:
        keywords = [
            "associate professor",
            "assistant professor",
            "professor",
            "lecturer",
            "senior lecturer",
            "researcher",
            "consultant",
        ]
        for kw in keywords:
            idx = lower.find(kw)
            if idx != -1:
                return text[idx : idx + len(kw)].strip()

    return None


def build_query(row: pd.Series, name_column: str, extra_cols: Optional[List[str]]) -> Optional[str]:
    """Create a Google query string based on the person's name and any extra info."""
    if pd.isna(row.get(name_column)):
        return None

    parts = [str(row[name_column]).strip()]
    if extra_cols:
        for col in extra_cols:
            val = row.get(col)
            if pd.notna(val) and str(val).strip():
                parts.append(str(val).strip())

    # Add generic keywords to guide Google
    parts.append("university hospital department profile")
    return " ".join(parts)


def auto_fill(
    df: pd.DataFrame,
    name_column: str,
    target_columns: List[str],
    context_columns: Optional[List[str]] = None,
    max_rows: Optional[int] = None,
) -> pd.DataFrame:
    """
    For each row with missing target_columns, run a Google search and try to
    infer values from the page snippets.
    """
    if context_columns is None:
        context_columns = []

    processed = 0
    for idx, row in df.iterrows():
        if max_rows is not None and processed >= max_rows:
            break

        missing_targets = [
            col for col in target_columns if col in df.columns and pd.isna(row.get(col))
        ]
        if not missing_targets:
            continue

        query = build_query(row, name_column=name_column, extra_cols=context_columns)
        if not query:
            continue

        try:
            text = google_search(query)
        except Exception as e:
            print(f"Row {idx}: Google search failed: {e}")
            continue

        changed = False
        for col in missing_targets:
            guessed = extract_field_from_text(text, col)
            if guessed:
                df.at[idx, col] = guessed
                changed = True
                print(f"Row {idx}: Filled '{col}' with '{guessed}'")

        if changed:
            processed += 1

    return df


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description=(
            "Auto-fill missing columns (e.g., department, interests) for people in a CSV/XLSX "
            "by scraping Google search results. Use responsibly."
        )
    )
    parser.add_argument(
        "input_file",
        help="Path to input CSV/XLSX file.",
    )
    parser.add_argument(
        "--name-column",
        required=True,
        help="Column name that contains the person's name (e.g. 'Name').",
    )
    parser.add_argument(
        "--targets",
        required=True,
        nargs="+",
        help="Column names to fill when empty (e.g. Department Title).",
    )
    parser.add_argument(
        "--context",
        nargs="*",
        default=None,
        help="Optional extra columns used to make the Google query more specific.",
    )
    parser.add_argument(
        "--output-file",
        help="Optional output file path. Default: inputname_filled.csv/xlsx.",
    )
    parser.add_argument(
        "--max-rows",
        type=int,
        default=None,
        help="Maximum number of rows for which to perform Google searches (for testing).",
    )
    parser.add_argument(
        "--delay",
        type=float,
        default=5.0,
        help="Seconds to wait between Google requests (default: 5). Increase to be safer.",
    )
    return parser.parse_args()


def main() -> None:
    args = parse_args()

    # Adjust global pause used in google_search
    global google_search
    base_google_search = google_search

    def wrapped_google_search(query: str) -> str:
        return base_google_search(query, pause=args.delay)

    google_search = wrapped_google_search  # type: ignore

    df = read_table(args.input_file)

    missing_any = df[args.targets].isna().any(axis=1)
    print(f"Total rows: {len(df)}, rows with any missing targets: {missing_any.sum()}")

    df_filled = auto_fill(
        df,
        name_column=args.name_column,
        target_columns=args.targets,
        context_columns=args.context,
        max_rows=args.max_rows,
    )

    out_path = write_table(df_filled, args.input_file, args.output_file)
    print(f"Saved filled data to: {out_path}")


if __name__ == "__main__":
    main()

