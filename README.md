# ametone-ytdlp

A source plugin for [Ametone](https://github.com/sadigaxund/Ametone): paste a YouTube link or type search terms in
Ametone's Import tab, and the server fetches the audio with [yt-dlp](https://github.com/yt-dlp/yt-dlp).

A link to a playlist lists its tracks to pick from (the first 500). A link to a video opens that video, also when it
names a playlist too.

Only download what you have the right to keep.

## Install

On a Docker server, add it to the compose file and restart:

```yaml
environment:
  AMETONE_PLUGINS: "ametone-ytdlp"
```

Or in Ametone: Settings › Plugins › Add Plugin, type `ametone-ytdlp`, then Restart Now when asked.

For development, beside an Ametone checkout:

```sh
pip install -e ../ametone-ytdlp   # into Ametone's dev environment
```

yt-dlp needs a JavaScript runtime for YouTube; the Ametone Docker image includes Deno. Keep the plugin current
(YouTube breaks old yt-dlp versions often): "Update Plugins on Start" in Settings › Plugins is on by default.

## Licence

Apache-2.0.
