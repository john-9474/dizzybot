# DizzyBot

DizzyBot is a fully open-source, self-hosted Discord music bot written in Python. It uses
[Lavalink](https://lavalink.dev/) for voice playback and is designed for Docker hosts, including
Unraid.

The project is deliberately easy to fork. Queueing, source resolution, playback, interactive
controls, permissions, settings, presentation, commands, health checks, and runtime lifecycle all
have public base classes and first-party default subclasses. A single composition module selects the
implementations.

## Features

- YouTube videos and playlists
- YouTube Music links (through the YouTube source)
- SoundCloud tracks and sets
- Spotify track, album, and playlist links mirrored to YouTube or SoundCloud
- Apple Music tracks, albums, and playlists mirrored to YouTube or SoundCloud
- Optional TIDAL tracks, albums, and playlists mirrored to YouTube or SoundCloud
- Bandcamp tracks and albums
- Persistent per-server internet radio stations, with no stations imposed by default
- Live radio metadata in the playback panel when a station publishes it
- Slash commands only; no message-content intent
- Independent queues and playback in multiple Discord servers
- Pause, resume, seek, volume, queue editing, shuffle, and track/queue repeat
- An automatically updated Now Playing panel with Previous, Play/Pause, Skip, Stop, and Shuffle buttons
- SQLite-backed per-server settings with automatic migrations
- Configurable same-channel permissions plus administrator/DJ-role overrides
- Configurable idle and empty-channel disconnects, with DJ-controlled 24/7 mode
- Docker health endpoints and pinned Lavalink plugins
- One-container Unraid template with bundled private Lavalink
- Published `linux/amd64` and `linux/arm64` image workflow

Spotify, Apple Music, and TIDAL are metadata sources rather than audio sources. DizzyBot uses
[LavaSrc mirroring](https://github.com/topi314/LavaSrc/blob/4.8.3/README.md): the selected service supplies metadata and
a playable match is found on YouTube or SoundCloud. Bandcamp, YouTube, SoundCloud, and saved radio
streams are relayed directly by Lavalink. Operators must follow the terms of every configured media
service. DizzyBot does not bypass DRM, download media, or cache audio.

## Unraid: one-container installation

Unraid users do not need to clone the repository, manage Compose, create a Lavalink container, or
publish any ports. The Community Applications template deploys
`ghcr.io/john-9474/dizzybot-standalone:latest`, which contains both DizzyBot and its private Lavalink
process.

Once the Community Applications listing is published:

1. Open **Apps** in Unraid and search for **DizzyBot**.
2. Select **Install** and enter the Discord bot token. Spotify and TIDAL credentials are optional;
   Apple Music and Bandcamp work without additional credentials.
3. Select **Apply**. The template creates the appdata mapping and starts the single container.

The Unraid form exposes every user-facing bot default and deployment-wide limit under **Show more
settings**. Unraid turns those fields directly into container environment variables; it does not
read this repository's `.env` file and does not require a custom YAML file.

The standalone image generates its internal Lavalink password automatically. It runs the bot and
Lavalink as Unraid's standard UID/GID `99:100`, persists server settings under
`/mnt/user/appdata/dizzybot`, supervises both processes, and stops the whole container if either one
fails. The source for the listing is [`templates/dizzybot.xml`](templates/dizzybot.xml).

Unraid stores an installed app's form as a local template. Consequently, newly added fields may not
appear when only the container image is updated. Existing installations can add the documented
environment variable manually, or install from a fresh Community Applications template while
retaining the `/mnt/user/appdata/dizzybot` mapping and its database.

The template and image publication workflow are included in this repository. The listing will become
searchable after a tagged image has been published to the public GHCR package and the template has
passed the Community Applications **Validate and Scan** submission.

## Quick start with Docker Compose

Prerequisites:

- Docker Engine with Docker Compose v2
- A Discord application and bot token
- Optional Spotify developer application for Spotify links
- Optional LavaSrc-compatible TIDAL token for TIDAL links and searches

1. In the [Discord Developer Portal](https://discord.com/developers/applications), create an
   application and bot. You do not need to enable Message Content Intent.
2. Generate an invite under **OAuth2 > URL Generator** with the `bot` and
   `applications.commands` scopes. Grant `View Channels`, `Send Messages`, `Embed Links`,
   `Connect`, `Speak`, and `Use Slash Commands`.
3. Clone this repository, copy the environment template, and edit `.env`:

   ```sh
   cp .env.example .env
   ```

   Set `DISCORD_TOKEN` to the bot token and `LAVALINK_PASSWORD` to a long random value. The same
   Lavalink password is passed to both containers automatically. The repository ignores `.env`, but
   you should still restrict access to it and never commit or share it. This `.env` file is read by
   Docker Compose for variable substitution; DizzyBot does not search for or load `.env` files.

4. Start both containers:

   ```sh
   docker compose up --detach --build
   docker compose ps
   ```

The bot and Lavalink communicate over a private Compose network. Lavalink's port and the bot's
health port are not published to the host by default.

For released images, set `DIZZYBOT_VERSION` in `.env`, then run `docker compose pull` followed by
`docker compose up --detach`. The Compose file points to
`ghcr.io/john-9474/dizzybot` and `ghcr.io/john-9474/dizzybot-lavalink`.

## YouTube setup

YouTube playback uses the yt-dlp source built into LavaSrc. The image bundles pinned yt-dlp and Deno
executables for both `linux/amd64` and `linux/arm64`, so no Google account, cookies, converter site, or
extra container is required. yt-dlp resolves the playable stream and Lavalink relays it directly to
Discord; DizzyBot does not save or cache media files.

YouTube changes its playback interface frequently. DizzyBot therefore pins yt-dlp so image builds are
reproducible, while subsequent DizzyBot releases can update the extractor independently of Lavalink.
Playback prefers a direct audio-only stream and can use the audio from a direct MP4 stream when
YouTube offers no audio-only format. Both audio images bundle yt-dlp 2026.12.06, including its
updated YouTube player clients and embedded-player fallback.
Occasional videos may still be unavailable because of regional, age, account, or rights restrictions.

## Music sources

YouTube, YouTube Music, SoundCloud, Apple Music, and Bandcamp are available without provider
credentials. Apple Music is a metadata source: the bundled LavaSrc plugin obtains its public media
API token and mirrors matches to YouTube or SoundCloud. Set `APPLE_MUSIC_COUNTRY_CODE` to a
two-letter storefront code if the default `GB` is not appropriate. Bandcamp public tracks and albums
are loaded directly by Lavalink.

SoundCloud playback uses a small bundled Lavalink plugin that extends LavaPlayer's existing
SoundCloud source with AAC in fragmented MP4 HLS streams. It retains SoundCloud search, sets,
metadata, preview filtering, and legacy MP3/Opus support. Audio is streamed into LavaPlayer's existing
decoder, with segment-aware seeking and periodic renewal of signed media URLs. Both packaged audio
images include the plugin; no extra account, container, or operator setting is needed.
When a public SoundCloud track link has no supported audio format, the plugin searches YouTube, then
Bandcamp. It queues a match only when the title, artist, and duration agree with the original.

For `/play` searches, `source` can be `auto`, `youtube`, `soundcloud`, `spotify`, `apple_music`,
`tidal`, or `bandcamp`. You can also choose any configured source as a server's default with
`/settings search-provider`. A URL automatically selects its matching source regardless of that
default.

### Spotify

Create an application in the [Spotify Developer Dashboard](https://developer.spotify.com/dashboard)
and add these values to `.env`:

```dotenv
SPOTIFY_CLIENT_ID=your-client-id
SPOTIFY_CLIENT_SECRET=your-client-secret
SPOTIFY_COUNTRY_CODE=GB
```

Restart the stack after changing these values. Spotify is enabled automatically when both the client
ID and client secret are present. It is optional: without both credentials, YouTube and SoundCloud
remain available and Spotify requests return a configuration error. Current Spotify development-mode
accounts require the application owner to have Premium and are subject to Spotify's user and quota
limits.

For public playlists rejected by Spotify's development-mode API or LavaSrc's generated-playlist
restriction, the bundled source reads the public web-player metadata and paginates beyond the embed
widget's first 100 tracks. It needs no Spotify account login or browser cookies, and playback
continues through LavaSrc's YouTube and
SoundCloud mirrors. This fallback uses an undocumented Spotify endpoint and may need updating when
Spotify changes its web player. Private playlists are unavailable.

The default playlist import and queue limits are 500 tracks. Existing Unraid installations retain
their saved **Playlist Import Limit**; increase it from 100 to 500 in the container settings to import
longer playlists. Compose users can set `PLAYLIST_TRACK_LIMIT=500` in `.env`.

### TIDAL

TIDAL support is optional because LavaSrc requires a compatible API token. Add it to `.env` or the
TIDAL Token field in the Unraid template:

```dotenv
TIDAL_TOKEN=your-lavasrc-compatible-token
TIDAL_COUNTRY_CODE=GB
```

Restart the container after changing it. TIDAL activates automatically when the token is non-empty;
without one, its commands return an actionable configuration error and all other sources continue to
work. DizzyBot does not collect TIDAL login details or browser session cookies, and the project does
not issue provider tokens.

The provided Compose stack reads all credentials from `.env`. Both containers also understand
`*_FILE` variants for custom deployments that mount Docker secrets instead; supported names include
`DISCORD_TOKEN_FILE`, `LAVALINK_PASSWORD_FILE`, `SPOTIFY_CLIENT_ID_FILE`, and
`SPOTIFY_CLIENT_SECRET_FILE`, and `TIDAL_TOKEN_FILE`.

Amazon Music and Pandora are not supported by the pinned Lavalink plugins. Deezer, Qobuz, Yandex
Music, VK Music, and JioSaavn are not enabled because their LavaSrc integrations play directly and
may require private account/session credentials, decryption material, or region-specific setup.
They can be evaluated separately in a fork without weakening the default public image.

## Internet radio

DizzyBot can relay direct internet radio streams through Lavalink. It deliberately ships with an
empty station list: each Discord server chooses and names its own stations. For example, a DJ or
administrator can save a Radio.co listen endpoint with:

```text
/radio add name:House Nation url:https://streaming.radio.co/s06bd9d805/listen
```

Then any member who meets the normal voice-channel rules can use `/radio play name:House Nation`.
Both modern HTTPS streams and older HTTP Icecast/SHOUTcast streams are supported. Use the direct
audio endpoint—usually returning a content type such as `audio/mpeg`—rather than a station's web
player page. Plain HTTP works for legacy stations but is not encrypted in transit.

For Icecast and SHOUTcast streams that publish ICY `StreamTitle` metadata, the playback panel adds
an **On air** field and refreshes it when the station changes its current track or programme. Radio
metadata is optional: streams that omit it continue playing with the normal station-only panel.
Absolute Radio and other Bauer stations are also supported through their public now-playing feed,
which avoids the blank metadata caused by personalised adverts at the start of those streams.

Adding and removing stations requires an administrator or the configured DJ role. This is important
because the saved URL causes the self-hosted audio service to make an outbound connection. URLs with
embedded credentials and URLs resolving to local, private, link-local, or reserved addresses are
blocked by default. A trusted private deployment can opt in with
`bot.allow_private_radio_streams: true`. Radio streams remain subject to the configured idle/empty
channel timeout and 24/7 mode. If an upstream live stream times out or ends unexpectedly, DizzyBot
reloads its media URL and attempts to reconnect up to three times before continuing with the queue.

## Commands

| Command | Behavior |
| --- | --- |
| `/play query [source]` | Search or queue a supported track/playlist URL; joins automatically |
| `/playnext query [source]` | Add a song or playlist to the front of the queue; starts playback if idle |
| `/join`, `/leave` | Join, or stop/clear/disconnect |
| `/pause`, `/resume`, `/skip`, `/stop` | Control current playback |
| `/queue [page]`, `/nowplaying` | Inspect playback and the upcoming queue |
| `/remove position`, `/move from_position to_position` | Edit upcoming tracks |
| `/clear`, `/shuffle` | Clear upcoming tracks, or toggle shuffle on/off |
| `/repeat mode` | Select `off`, `track`, or `queue` |
| `/volume percent` | Set session volume from 0–100 |
| `/seek position` | Seek using seconds, `MM:SS`, or `HH:MM:SS` |
| `/radio add name url` | Save a direct stream URL (DJ role or administrator) |
| `/radio play name` | Play or queue a saved station; station names autocomplete |
| `/radio playrandom` | Play or queue a randomly selected saved station |
| `/radio list` | List saved stations with Previous and Next page buttons |
| `/radio remove name` | Remove a saved station (DJ role or administrator) |
| `/settings show` | Display persistent settings (Manage Server required) |
| `/settings volume` | Change the default volume |
| `/settings idle-timeout` | Change empty/idle voice disconnect time from 30–86400 seconds |
| `/settings 24-7` | Enable or disable persistent voice connection (DJ role or administrator) |
| `/settings dj-role` | Set the role allowed to control an active session remotely |
| `/settings search-provider` | Select the default provider for text searches |
| `/settings reset` | Restore all deployment defaults |

Normal members must be in the bot's voice channel. Administrators and the configured DJ role may
control an existing session remotely, but no command silently moves an active player to another voice
channel.

When playback starts, DizzyBot posts one Now Playing panel in the active announcement channel and
edits that message as the session changes. It shows the title, artist, artwork when available,
playback time, requester, source, volume, repeat mode, current queue position, and the playlist name
and playlist position when applicable. The buttons use the same voice-channel and DJ/administrator
rules as slash commands. Previous returns to the last successfully played or manually skipped track;
failed tracks are excluded from history. Panels are disabled when playback stops or the bot leaves.
The Shuffle button turns green while enabled. Press it again (or use `/shuffle`) to restore the
original order of the remaining queue without interrupting the current track. Tracks added while
shuffle is on join the shuffled queue; turning it off places those additions in their request order.
Tracks already played or removed are not restored. Stopping playback resets shuffle to off.
Adding a playlist through `/play` or `/playnext` also turns shuffle off and restores the remaining
queue's original order. Adding individual songs keeps the current shuffle setting.
Use `/playnext` to put a new song immediately after the current track. It accepts the same searches,
URLs, and source options as `/play`, and playlists are inserted as a block in their existing order.
These requests stay ahead of the regular queue while shuffle is enabled. `/move` repositions songs
already in the queue. Both commands leave the current track playing.
During song playback, the active panel refreshes its playback time every 15 seconds using the audio
service's current position. Periodic timer edits pause while playback is paused. Radio streams
continue to show **Live stream**, with separate updates for on-air metadata.
By default, a public command response deletes and reposts the active panel so it remains the latest
bot message in its channel. Set `bot.repost_player_controls: false` (or the corresponding advanced
Unraid option) to keep editing the original panel in place instead.

By default, DizzyBot leaves five minutes after playback becomes idle or the voice channel has no
human listeners. Administrators can change that delay with `/settings idle-timeout`. Members with the
configured DJ role can use `/settings 24-7 enabled:true` to suppress automatic departure, or
`enabled:false` to restore it. Administrators can also toggle 24/7 mode as an emergency override.
24/7 mode keeps an active connection open; it does not restore a voice session after a bot restart.

## Configuration

There are three deployment interfaces and one persistent per-server layer:

| Interface | Intended use | How values reach DizzyBot |
| --- | --- | --- |
| Unraid template fields | Normal one-container Unraid installations | Unraid creates container environment variables |
| `.env` | The supplied Docker Compose stack only | Compose substitutes values into `compose.yaml`, which passes them to the containers |
| `config.yml` | Advanced/custom Docker deployments and forks | DizzyBot reads the mounted YAML file directly |
| `/settings` commands | Individual Discord-server preferences | Values are persisted in `/data/dizzybot.sqlite3` |

[`config.example.yml`](config.example.yml) is the canonical structured reference and contains every
ordinary application setting, including internal defaults used by the packaged images. A custom
deployment can copy it and mount the result at `/etc/dizzybot/config.yml:ro`. Normal Unraid users do
not need this mount, and `.env` is not used by Unraid.

The Unraid template and Compose `.env.example` expose the user-relevant bot options: default volume,
idle timeout, default 24/7 mode, default search source, playlist/queue/radio limits, private radio
access, and player-panel reposting. Database, health, and private Lavalink connection values remain
internal in the standalone image because changing them would conflict with its volume, health check,
or bundled audio process.

Environment variables beginning with `DIZZYBOT__` override nested YAML keys. For example:

```dotenv
DIZZYBOT__BOT__DEFAULT_VOLUME=60
DIZZYBOT__BOT__PLAYLIST_TRACK_LIMIT=200
DIZZYBOT__BOT__RADIO_STATION_LIMIT=25
DIZZYBOT__BOT__REPOST_PLAYER_CONTROLS=false
DIZZYBOT__BOT__COMMAND_SYNC_GUILD_ID=123456789012345678
DIZZYBOT__HEALTH__PORT=8081
```

Configuration precedence is `DIZZYBOT__...` environment override, direct credential or credential
file, YAML, then built-in default. Playlist and total queue limits must be between 1 and 500. A
development guild ID makes slash commands sync immediately to that guild; leave it as `null` in
production to use global commands.

Default volume, idle timeout, 24/7 mode, and search source are starting values for each Discord
server. Once changed through `/settings`, the server's SQLite value takes precedence over the
deployment default. `/settings reset` restores the currently configured deployment defaults. Queue,
playlist-import, and saved-radio limits remain deployment-wide caps.

Persistent server settings and saved radio stations live in `/data/dizzybot.sqlite3`. Queues, voice
sessions, repeat state, and session volume intentionally do not survive restarts. Back up the `/data`
volume before upgrades; database migrations run automatically before Discord connects. The default
radio station limit is 50 per server and can be configured from 1 to 100.

Health endpoints are:

- `/health/live`: the process and HTTP server are running
- `/health/ready`: storage is migrated and Discord and Lavalink are connected

### Playback troubleshooting

For a failed track, capture logs from both the bot and Lavalink. On Unraid, run the following in the
host terminal, using the installed container's name if it differs from `DizzyBot`:

```sh
docker logs --since 10m --timestamps DizzyBot > /tmp/dizzybot-playback.log 2>&1
```

The standalone image merges both processes' standard error into standard output, so the Unraid
container log includes Python bot errors alongside Lavalink messages.

For the Compose deployment:

```sh
docker compose logs --since 10m --timestamps bot lavalink > dizzybot-playback.log 2>&1
```

Capture the logs immediately after reproducing the failure. Include the first error and its
`Caused by` lines; an excerpt beginning with `at io.undertow...` is already partway through a stack
trace. The bot logs playback exceptions with the track title, source, server ID, and Lavalink's
message, severity, and cause. A stuck-track warning also includes the configured threshold.

YouTube errors such as `Sign in to confirm you're not a bot` or `Please sign in` occur while
resolving the selected video's audio, even if a Spotify playlist imported successfully. Update the
audio image (or the combined standalone image) to get the current bundled yt-dlp extractor. The
message alone cannot distinguish an outdated extractor from YouTube restricting that video or the
server's session/IP. An update cannot guarantee access to every video. LavaSrc tries another mirror
provider when a search fails, but does not retry SoundCloud if a selected YouTube result fails later
during playback. DizzyBot reports that failure and continues with the queue. A Discord gateway
`RESUMED session` message is informational and unrelated to these extractor errors.

An HTTP 403 from `YtdlpAudioTrack` during a Spotify track is a failure fetching its YouTube mirror.
The bundled source fixes LavaSrc 4.8.3's query-string byte ranges and honours yt-dlp's audio
availability timestamp; rebuild/update the audio image or combined standalone image to apply it.
See [LavaSrc #345](https://github.com/topi314/LavaSrc/issues/345). Provider restrictions can still
cause 403s. There is no three-song failure limit: failed songs are skipped until the queue is
exhausted. The three-attempt limit applies only to reconnecting an individual radio stream.
`Starting track` logs include the number of remaining songs, and `Playback queue exhausted`
precedes the normal idle countdown. A five-minute idle disconnect by itself does not show why
the queue ran out; retain the preceding playback logs.

`RejectedExecutionException` mentioning `LavalinkPlayer.onTrackStart` and a `Terminated` scheduled
executor indicates a shut-down Lavalink session. Restart the standalone container, or both Compose
services with `docker compose restart`, to establish a fresh session. This error alone does not
identify a SoundCloud media failure; retain the earlier logs to distinguish the two.

SoundCloud tracks are reloaded before playback, and Wavelink's request cache is disabled so that
reload reaches Lavalink. If a fresh track still fails, its underlying provider error is needed to
diagnose the failure. Older images using Lavalink's original SoundCloud reader report
`Did not detect any supported formats` for AAC-only tracks. Update the audio image as well as the bot
(the standalone Unraid image contains both). Startup should report the `dizzybot-sources` plugin.
Custom Lavalink deployments need the bundled plugin and must disable the original SoundCloud source
as shown in `deploy/lavalink/application.yml`.

## Customizing a fork

Public contracts are in `src/dizzybot/contracts`, default behavior is in
`src/dizzybot/defaults`, and [`composition.py`](src/dizzybot/composition.py) is the only intended
class-selection point.

For example, a fork can reverse every batch added to a queue:

```python
from dizzybot.defaults.queue import DefaultQueue
from dizzybot.domain import Track


class ReverseQueue(DefaultQueue):
    def enqueue(self, tracks: tuple[Track, ...]) -> None:
        super().enqueue(tuple(reversed(tracks)))
```

Then change only the queue factory in `build_services`:

```python
players = DefaultPlayerManager(
    audio,
    settings,
    presenter,
    player_factory=DefaultGuildPlayer,
    queue_factory=ReverseQueue,
    queue_limit=config.bot.queue_track_limit,
)
```

The same pattern applies to `BaseAudioBackend`, `BaseTrackResolver`, `BaseGuildPlayer`,
`BasePermissionPolicy`, `BaseSettingsRepository`, `BasePresenter`, command bases, the health service,
`BasePlaybackControls`, `BaseRadioRepository`, `BaseRadioResolver`,
`BaseRadioMetadataProvider`, and runtime. There is
intentionally no dynamic plugin loader or import-path configuration.

## Development

Python 3.13 and [uv](https://docs.astral.sh/uv/) are recommended:

```sh
uv sync --locked --extra dev
uv run ruff format --check src tests
uv run ruff check src tests
uv run pyright
uv run pytest
uv run pip-audit
```

Validate a configuration without connecting to Discord:

```sh
DISCORD_TOKEN=dummy LAVALINK_PASSWORD=dummy \
  uv run dizzybot --config config.example.yml --check-config
```

Live provider tests are deliberately not part of required CI because upstream search results and
availability are nondeterministic. Unit and integration tests use recorded payloads and fake service
boundaries. Pull requests build the bot-only, Lavalink, and standalone containers; version tags
publish all three as multi-architecture GHCR images with provenance and an SBOM.

## License

DizzyBot is licensed under [GNU GPL version 3](LICENSE). Lavalink and its plugins are separate
projects distributed under their respective licenses.
