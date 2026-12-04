import asyncio
from datetime import date

import httpx

from src.public_creator_sources import video_chart


def test_weekly_chart_resolves_the_anniversary_and_keeps_observation_date():
    def reply(request):
        if request.url.path.endswith("archive.html"):
            data = '<a href="202548.html">2025/12/04</a><a href="202648.html">2026/12/03</a>'
        else:
            assert request.url.path.endswith("/202548.html")
            data = ('<div class="pagetitle">Week ending 2025/12/04</div><table id="weeklytable"><tbody>'
                    '<tr><td>3</td><td>-</td><td><a href="../video/abcdefghijk.html">Holiday song</a></td>'
                    '<td>5</td><td>2</td><td>x</td><td>350,000</td><td>-</td></tr></tbody></table>')
        return httpx.Response(200, text=data)

    async def run():
        async with httpx.AsyncClient(transport=httpx.MockTransport(reply)) as client:
            return await video_chart(client, date(2026, 12, 4))
    row, = asyncio.run(run())
    assert row["published_at"] == "2025-12-04"
    assert row["publication_basis"] == "historical_chart_week"
    assert row["url"].endswith("watch?v=abcdefghijk")
    assert row["evidence_url"].endswith("202548.html")
    assert "350,000" in row["attention"]


def test_cross_vendor_discovery_keeps_listing_and_community_dates():
    from src.public_creator_sources import huggingface_posts, openrouter_models

    def reply(request):
        if request.url.host == "openrouter.ai":
            return httpx.Response(200, json={"data": [
                {"id": "vendor/model", "name": "Model", "description": "New capabilities.", "created": 1796317200},
                {"created": 100, "description": "Archived model."},
            ]})
        return httpx.Response(200, json={"socialPosts": [
            {"publishedAt": "2026-12-03T17:00:00Z", "rawContent": "New tool.", "author": {"name": "author"},
             "url": "/posts/author/1", "numComments": 2},
        ]})

    async def run():
        day = date(2026, 12, 4)
        async with httpx.AsyncClient(transport=httpx.MockTransport(reply)) as client:
            return await openrouter_models(client, day, day), await huggingface_posts(client, day, day)

    models, posts = asyncio.run(run())
    assert [m["url"] for m in models] == ["https://openrouter.ai/vendor/model"]
    assert models[0]["publication_basis"] == "catalog_listing"
    assert posts[0]["published_at"] == "2026-12-04T01:00:00+08:00"
    assert posts[0]["content"] == "New tool."
