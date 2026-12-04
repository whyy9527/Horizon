"""Dated public catalog records and archived video chart observations."""
import asyncio
from datetime import date, datetime, timedelta
import re
from urllib.parse import urljoin, urlsplit

from zoneinfo import ZoneInfo

from bs4 import BeautifulSoup
import httpx


BEIJING = ZoneInfo("Asia/Shanghai")


async def github(client, query):
    response = await client.get("https://api.github.com/search/repositories", params={
        "q": query, "sort": "stars", "per_page": 35,
    })
    response.raise_for_status()
    async def record(r):
        row = dict(title=r["full_name"], url=r["html_url"], source="GitHub",
                   published_at=r["created_at"], publication_basis="repository_created",
                   content=r["description"], attention=f"GitHub · {r['stargazers_count']} stars")
        # Project authors often embed their demo still in the README.
        readme_url = f"https://raw.githubusercontent.com/{r['full_name']}/{r['default_branch']}/README.md"
        try:
            readme = await client.get(readme_url)
            if readme.is_success:
                for match in re.finditer(r'!\[[^\]]*\]\(([^\s)]+)\)|<img\b[^>]*?src=["\']([^"\']+)', readme.text, re.I):
                    image = urljoin(readme_url, match[1] or match[2])
                    parts = urlsplit(image)
                    if (parts.scheme == "https" and parts.hostname in {"raw.githubusercontent.com","i.ytimg.com","img.youtube.com","user-images.githubusercontent.com"}
                            and parts.path.lower().endswith((".jpg",".jpeg",".png",".webp"))
                            and not any(name in parts.path.lower() for name in ("badge","logo","icon"))):
                        row["cover_url"] = image
                        break
        except httpx.HTTPError:
            pass  # The repository record is still available to consumers.
        return row
    return await asyncio.gather(*(record(r) for r in response.json()["items"] if r.get("description") and not r["fork"]))


async def models(client, cutoff, day):
    response = await client.get("https://huggingface.co/api/models", params={"sort": "trendingScore", "limit": 100})
    response.raise_for_status()
    async def card(r):
        name = r["id"]
        url = f"https://huggingface.co/{name}"
        resp = await client.get(f"{url}/raw/main/README.md")
        if not resp.is_success:
            return None
        body = re.sub(r"\A---.*?\n---\s*", "", resp.text, flags=re.S)
        lines = [line.strip() for line in body.splitlines() if len(line.strip()) >= 45
                 and not line.lstrip().startswith(("<", "!", "|", "[!", "```"))]
        if lines:
            return dict(title=name, url=url, source="Hugging Face", published_at=r["createdAt"],
                        publication_basis="model_repository_created", content="\n".join(lines),
                        attention=f"Hugging Face · {r['likes']} likes")
    recent = [r for r in response.json() if cutoff <= date.fromisoformat(r["createdAt"][:10]) <= day]
    return [r for r in await asyncio.gather(*(card(r) for r in recent[:20])) if r]


async def huggingface_posts(client, cutoff, day):
    response = await client.get("https://huggingface.co/api/posts", params={"limit": 50})
    response.raise_for_status()
    rows = []
    for post in response.json()["socialPosts"]:
        published = datetime.fromisoformat(post["publishedAt"].replace("Z", "+00:00")).astimezone(BEIJING)
        body = post["rawContent"].strip()
        if not body or not cutoff <= published.date() <= day:
            continue
        headline = body.splitlines()[0][:160]
        if headline == body:
            headline = f"{post['author']['name']}: {headline}"
        rows.append(dict(title=headline, url=urljoin("https://huggingface.co", post["url"]),
                         source="Hugging Face Posts", published_at=published.isoformat(), publication_basis="community_post",
                         content=body, attention=f"Hugging Face · {post['numComments']} comments"))
    return rows


async def openrouter_models(client, cutoff, day):
    response = await client.get("https://openrouter.ai/api/v1/models")
    response.raise_for_status()
    rows = []
    for model in response.json()["data"]:
        listed = datetime.fromtimestamp(model["created"], tz=BEIJING)
        if cutoff <= listed.date() <= day and model.get("description"):
            rows.append(dict(title=model["name"], url="https://openrouter.ai/" + model["id"],
                             source="OpenRouter", published_at=listed.isoformat(), publication_basis="catalog_listing",
                             content=model["description"]))
    return rows


async def artificial_analysis_articles(client, cutoff, day, failures):
    index = await client.get("https://artificialanalysis.ai/articles")
    index.raise_for_status()
    page = BeautifulSoup(index.text, "html.parser")
    links = page.select('a[href^="/articles/"]:has(h3):has(p)')
    if not links:
        raise ValueError("Artificial Analysis article index has no dated cards")

    records = []
    for link in links:
        url = urljoin(str(index.url), link["href"])
        try:
            listed = datetime.strptime(link.p.get_text(strip=True), "%B %d, %Y").date()
            if not cutoff <= listed <= day:
                continue
            article = await client.get(url)
            article.raise_for_status()
            doc = BeautifulSoup(article.text, "html.parser")
            published = doc.select_one('meta[property="article:published_time"]')
            body = doc.select_one('[data-sanity*="path=body"]') or doc.select_one("main main")
            if not published or not body:
                raise ValueError("Missing AA publication date or article body")
            stamp = date.fromisoformat(published["content"][:10])
            if not cutoff <= stamp <= day:
                continue
            paragraphs = [node.get_text(" ", strip=True) for node in body.select("p, li") if not node.find("p")]
            content = "\n".join(filter(None, paragraphs))
            if not content:
                raise ValueError("Empty AA article body")
            record = dict(title=link.h3.get_text(" ", strip=True), url=url, source="Artificial Analysis",
                          published_at=stamp.isoformat(), publication_basis="analysis_published", content=content)
            image = doc.select_one('meta[property="og:image"][content]')
            if image:
                record["cover_url"] = urljoin(url, image["content"])
            records.append(record)
        except (httpx.HTTPError, ValueError, KeyError) as error:
            failures.append(dict(url=url, error=str(error)))
    return records


async def video_chart(client, day):
    root = "https://kworb.net/youtube/weekly/"
    page = await client.get(root + "archive.html")
    page.raise_for_status()
    anniversary = day.replace(year=day.year-1, day=28 if (day.month, day.day) == (2, 29) else day.day)
    weeks = {}
    for link in BeautifulSoup(page.text, "html.parser").select('a[href]'):
        stamp = link.get_text(strip=True)
        if re.fullmatch(r"\d{4}/\d{2}/\d{2}", stamp):
            ended = date.fromisoformat(stamp.replace("/", "-"))
            if abs((ended - anniversary).days) <= 7:
                weeks[ended] = urljoin(root, link["href"])
    if not weeks:
        raise ValueError("No chart for the previous year's matching week")
    ended = min(weeks, key=lambda d: (abs((d-anniversary).days), d))
    page = await client.get(weeks[ended])
    page.raise_for_status()
    doc = BeautifulSoup(page.text, "html.parser")
    if ended.strftime("%Y/%m/%d") not in doc.select_one(".pagetitle").get_text():
        raise ValueError("Video chart week does not match its archive record")
    rows = []
    for tr in doc.select("#weeklytable tbody tr"):
        cols = tr.find_all("td")
        link = tr.select_one('a[href*="/video/"]')
        if not link or len(cols) < 7:
            continue
        video = re.fullmatch(r".*/video/([\w-]{11})\.html", link["href"])
        if not video:
            continue
        vid = video[1]
        title = link.get_text(strip=True)
        rank, views = cols[0].get_text(strip=True), cols[6].get_text(strip=True)
        metric = f"Kworb YouTube 周榜第 {int(rank)} 名，当周 {int(views.replace(',', '')):,} 次观看。"
        rows.append(dict(title=title, url=f"https://www.youtube.com/watch?v={vid}", source="Kworb / YouTube",
                         published_at=ended.isoformat(), publication_basis="historical_chart_week",
                         content=f"{ended} 截止的一周，《{title}》在{metric}", attention=metric,
                         evidence_url=weeks[ended], cover_url=f"https://i.ytimg.com/vi/{vid}/hqdefault.jpg"))
    return rows


async def collect_creator_sources(day):
    cutoff = day - timedelta(days=30)
    async with httpx.AsyncClient(timeout=20, follow_redirects=True, headers={"User-Agent": "Horizon/1.0"}) as client:
        span = f"created:{cutoff}..{day} fork:false"
        aa_failures = []
        calls = {"artificial_analysis": artificial_analysis_articles(client, cutoff, day, aa_failures),
                 "huggingface_trending": models(client, cutoff, day),
                 "huggingface_posts": huggingface_posts(client, cutoff, day),
                 "openrouter_models": openrouter_models(client, cutoff, day),
                 "github_ai_tools": github(client, f"topic:ai {span}"),
                 "github_vibe_coded": github(client, f'"vibe-coded" in:description {span}'),
                 "youtube_chart_archive": video_chart(client, day)}
        items, receipts = {}, []
        for name, result in zip(calls, await asyncio.gather(*calls.values(), return_exceptions=True)):
            if isinstance(result, Exception):
                receipts.append(dict(source=name, status="error", error=str(result)))
            else:
                items.update((row["url"], row) for row in result)
                receipt = dict(source=name, status="ok", item_count=len(result))
                if name == "artificial_analysis" and aa_failures:
                    receipt.update(status="partial" if result else "error", failed_articles=aa_failures)
                receipts.append(receipt)
        return dict(date=day.isoformat(), items=list(items.values()), source_receipts=receipts)
