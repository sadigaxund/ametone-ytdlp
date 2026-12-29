"""YouTube links and search for Ametone, through yt-dlp.

An Ametone source plugin (plugin API 1; the interface is described in Ametone's `backend/ametone/sources.py`).
Item ids are YouTube video ids, as Ametone always used, so tracks saved before the plugin split keep their identity.
"""
import os
import logging
import re
import urllib.request
from typing import Callable, Optional
from urllib.parse import parse_qs, urlparse

__version__ = "1.5.0"

log = logging.getLogger("ametone.ytdlp")
_HOSTS = {"youtube.com", "www.youtube.com", "m.youtube.com", "youtu.be", "www.youtu.be", "music.youtube.com"}
_VID = re.compile(r"^[A-Za-z0-9_-]{11}$")
_LIST = re.compile(r"^[A-Za-z0-9_-]{2,64}$")
LIST_MAX = 500  # tracks of a playlist; Ametone shows no more
_ANSI = re.compile(r"\x1b\[[0-9;]*m|\[[0-9;]*m")
_PREFIX = re.compile(r"^(?:Failed to extract video info:\s*)?(?:ERROR:\s*)?(?:\[[\w:]+\]\s*)?(?:[\w-]{11}:\s*)?")

# (pattern in yt-dlp's message, what the user is told). First match wins.
_REASONS = [
    ("confirm your age", "This video is age-restricted: YouTube only plays it to signed-in accounts, so it can't be fetched."),
    ("not a bot", "YouTube is asking this server to sign in to prove it isn't a bot. Try again later."),
    ("private video", "This video is private."),
    ("members-only", "This video is for channel members only."),
    ("join this channel", "This video is for channel members only."),
    ("in your country", "This video is blocked in the server's country."),
    ("premieres in", "This video hasn't premiered yet."),
    ("live event will begin", "This live stream hasn't started yet."),
    ("video unavailable", "This video is unavailable (removed, or blocked by its owner)."),
    ("requested format is not available", "YouTube offers no audio format for this video."),
    ("unable to download webpage", "Couldn't reach YouTube. Check the server's internet connection."),
    ("timed out", "YouTube took too long to answer. Try again."),
]


def _ydl(**opts):
    import yt_dlp  # imported on first use: loading the plugin stays quick
    return yt_dlp.YoutubeDL({"quiet": True, "no_warnings": True, "noplaylist": True, **opts})


def _download_image(url: str) -> Optional[bytes]:
    """A picture from the web: https only (a page could name file:// or another scheme), at most 20 MB."""
    if not str(url).lower().startswith("https://"):
        return None
    with urllib.request.urlopen(url, timeout=15) as r:
        data = r.read(20 * 1024 * 1024 + 1)
    return data if 0 < len(data) <= 20 * 1024 * 1024 else None


class Missing(ValueError):
    """A playlist that is private, deleted or never was. Ametone words it by `missing`."""
    missing = True


class Tracks(list):
    """A playlist's tracks; `total`: how many it has when these are only the first of them."""
    total: Optional[int] = None


def _row(e: dict) -> dict:
    """A flat yt-dlp entry as one search result."""
    vid, thumbs = e["id"], e.get("thumbnails") or []
    return {
        "id": vid,
        "url": f"https://www.youtube.com/watch?v={vid}",
        "title": e.get("title"),
        "author": e.get("uploader") or e.get("channel"),
        "duration": e.get("duration"),
        "thumbnail": thumbs[-1].get("url") if thumbs else f"https://i.ytimg.com/vi/{vid}/hqdefault.jpg",
    }


def _song(r: dict) -> dict:
    """A song of YouTube Music as one search result."""
    artists = [a["name"] for a in r.get("artists") or [] if a.get("name")]
    thumbs = r.get("thumbnails") or []
    picture = re.sub(r"=w\d+-h\d+", "=w360-h360", thumbs[-1]["url"]) if thumbs else None
    return {**_row({"id": r["videoId"], "title": r.get("title"), "uploader": ", ".join(artists), "duration": r.get("duration_seconds")}),
            **({"thumbnail": picture} if picture else {}), "artists": artists, "album": (r.get("album") or {}).get("name")}


class Source:
    api = 1
    music_only = True  # search() takes music_only=False: Ametone's Music Only switch
    id = "ytdlp"
    name = "YouTube"
    hint = "Paste a YouTube link or type search terms"
    home = "https://www.youtube.com/"

    def item_id(self, url: str) -> Optional[str]:
        try:
            p = urlparse(url.strip() if "://" in url else "https://" + url.strip())
        except Exception:
            return None
        host = (p.hostname or "").lower()
        if host not in _HOSTS:
            return None
        if p.scheme not in ("http", "https"):
            raise ValueError(f"Invalid URL scheme: {p.scheme}. Only http/https allowed.")
        vid = None
        parts = [x for x in p.path.split("/") if x]
        if host.endswith("youtu.be"):
            vid = parts[0] if parts else None
        elif "watch" in p.path:
            vid = (parse_qs(p.query).get("v") or [None])[0]
        else:
            for i, part in enumerate(parts):
                if part in ("embed", "v", "shorts", "live") and i + 1 < len(parts):
                    vid = parts[i + 1]
                    break
        if not vid:
            raise ValueError("Could not find a video in this YouTube link.")
        if not _VID.match(vid):
            raise ValueError(f"Invalid YouTube video id: {vid}")
        return vid

    def info(self, url: str) -> dict:
        try:
            with _ydl() as y:
                i = y.extract_info(url, download=False)
        except Exception as e:
            raise RuntimeError(f"Failed to extract video info: {e}")
        return {
            "title": i.get("title"),
            "thumbnail": i.get("thumbnail"),
            "duration": i.get("duration"),
            "author": i.get("uploader"),
            "view_count": i.get("view_count"),
            "upload_date": i.get("upload_date"),  # YYYYMMDD
            "channel_id": i.get("channel_id"),
            "artist_ref": i.get("channel_id"),
            # A music track names its artists and album; a plain video keeps its channel as the one artist.
            "artists": [a for a in i.get("artists") or [] if a],
            "album": i.get("album"),
            "track": i.get("track_number"),
        }

    def search(self, query: str, limit: int = 30, music_only: bool = True) -> list:
        """Songs, or with `music_only` False every video. When the song search does not answer, every video too."""
        if music_only:
            try:
                return self.search_songs(query, limit)
            except Exception as e:
                log.warning("The song search did not work, all videos are searched: %s", e)
        with _ydl(extract_flat=True, skip_download=True) as y:
            res = y.extract_info(f"ytsearch{int(limit)}:{query}", download=False)
        return [_row(e) for e in res.get("entries") or [] if (e or {}).get("id")]

    def search_songs(self, query: str, limit: int = 4) -> list:
        """YouTube Music's songs (album versions), each with its length, artists and album, in one request; also for
        other plugins that match a track by its details."""
        from ytmusicapi import YTMusic
        return [_song(r) for r in YTMusic().search(query, filter="songs", limit=int(limit)) if _VID.match(r.get("videoId") or "")][: int(limit)]

    def _list_id(self, url: str) -> Optional[str]:
        """The playlist of a link that names only a playlist; None when it names a video, also with one beside it."""
        try:
            p = urlparse(url.strip() if "://" in url else "https://" + url.strip())
        except Exception:
            return None
        if (p.hostname or "").lower() not in _HOSTS or p.scheme not in ("http", "https"):
            return None
        q = parse_qs(p.query)
        found = (q.get("list") or [""])[0]
        path = p.path.rstrip("/")
        alone = path in ("/playlist", "/embed/videoseries") or (path == "/watch" and not q.get("v"))
        return found if alone and _LIST.match(found) else None

    def is_list(self, url: str) -> Optional[bool]:
        """Whether a link names a playlist alone, from its address (Ametone's optional `is_list`); None for other links."""
        if self._list_id(url):
            return True
        try:
            return False if self.item_id(url) else None
        except ValueError:
            return None

    def items(self, url: str) -> Optional[list]:
        """The tracks of a playlist's link, as search results to pick from (Ametone's optional `items`)."""
        found = self._list_id(url)
        if not found:
            return None
        import yt_dlp
        try:
            with _ydl(noplaylist=False, extract_flat="in_playlist", skip_download=True, playlistend=LIST_MAX) as y:
                i = y.extract_info(f"https://www.youtube.com/playlist?list={found}", download=False)
                entries = [e for e in i.get("entries") or [] if e]
        except yt_dlp.utils.DownloadError as e:
            low = str(e).lower()
            if any(w in low for w in ("does not exist", "private", "unviewable", "not available")):
                raise Missing("This playlist is private or does not exist.") from e
            raise
        # Private and deleted videos stay in a playlist as entries nobody can open.
        out = Tracks(_row(e) for e in entries if e.get("id") and e.get("title") not in ("[Private video]", "[Deleted video]"))
        if len(entries) >= LIST_MAX and (i.get("playlist_count") or 0) > LIST_MAX:
            out.total = i["playlist_count"]
        return out

    def fetch(self, url: str, dest_dir: str, item_id: str, progress: Callable[[float], None]) -> str:
        def hook(d):
            if d["status"] == "downloading":
                total = d.get("total_bytes") or d.get("total_bytes_estimate")
                if total:
                    progress(min(99.0, d.get("downloaded_bytes", 0) / total * 100.0))
            elif d["status"] == "finished":
                progress(100.0)

        # The highest-bitrate audio-only stream (usually ~160 kbps Opus), whatever its container; the muxed 'best'
        # is a last resort for videos without an audio-only format.
        with _ydl(format="bestaudio/bestaudio*/best", format_sort=["abr", "asr"],
                  outtmpl=os.path.join(dest_dir, f"{item_id}.%(ext)s"), progress_hooks=[hook]) as y:
            i = y.extract_info(url, download=True)
            return y.prepare_filename(i)

    def artist_image(self, channel_id) -> Optional[bytes]:
        """The channel's profile picture (uncropped when offered), as downloaded."""
        with _ydl(extract_flat=True, skip_download=True, playlist_items="0") as y:
            i = y.extract_info(f"https://www.youtube.com/channel/{channel_id}", download=False, process=False)
        thumbs = i.get("thumbnails") or []
        pic = next((t for t in thumbs if t.get("id") == "avatar_uncropped"), None)
        if pic is None:
            sq = [t for t in thumbs if t.get("width") and t.get("height") and 0.9 <= t["width"] / t["height"] <= 1.1]
            sq.sort(key=lambda t: t["width"], reverse=True)
            pic = sq[0] if sq else None
        if not pic or not pic.get("url"):
            return None
        return _download_image(pic["url"])

    def cover(self, url: str) -> Optional[bytes]:
        """The video's thumbnail: the best one yt-dlp lists that exists (not every size exists for every video)."""
        # The video's own address: for a link with a playlist in it (&list=) this quick look names no picture at all.
        with _ydl() as y:
            i = y.extract_info(f"https://www.youtube.com/watch?v={self.item_id(url)}", download=False, process=False)
        thumbs = [t for t in (i.get("thumbnails") or []) if t.get("url")]
        thumbs.sort(key=lambda t: (t.get("preference") or 0, t.get("width") or 0), reverse=True)
        # Largest first; old videos lack the big sizes, so the page's own pick (always there) ends the list.
        urls = [t["url"] for t in thumbs][:10] + [i.get("thumbnail")]
        for pic in [u for u in urls if u]:
            try:
                data = _download_image(pic)
            except Exception:
                continue
            if data:
                return data
        return None

    def friendly_error(self, e) -> Optional[str]:
        """A yt-dlp failure as one plain sentence; None when it isn't one."""
        mod = type(e).__module__ or ""
        msg = _ANSI.sub("", str(e)).strip()
        low = msg.lower()
        ours = mod.startswith("yt_dlp") or "failed to extract video info" in low or "[youtube]" in low or "error:" in low
        if not ours:
            return None
        if "403" in msg and "forbidden" in low:
            return "YouTube refused the download (HTTP 403). yt-dlp may be outdated: update plugins in Settings › Plugins."
        for needle, text in _REASONS:
            if needle in low:
                return text
        msg = _PREFIX.sub("", msg)
        msg = re.split(r"\s+(?:Use|See|Please report)\s+--?|\s+Use --", msg)[0].strip()
        return msg[:300] or "Something went wrong talking to YouTube."
