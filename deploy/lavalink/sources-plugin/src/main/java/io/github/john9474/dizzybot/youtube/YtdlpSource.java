package io.github.john9474.dizzybot.youtube;

import com.github.topi314.lavasrc.ExtendedAudioTrack;
import com.github.topi314.lavasrc.ytdlp.YtdlpAudioSourceManager;
import com.sedmelluq.discord.lavaplayer.tools.JsonBrowser;
import com.sedmelluq.discord.lavaplayer.track.AudioItem;
import com.sedmelluq.discord.lavaplayer.track.AudioTrack;
import com.sedmelluq.discord.lavaplayer.track.AudioTrackInfo;
import java.io.DataInput;
import java.io.IOException;
import java.time.Duration;
import java.util.ArrayList;
import java.util.LinkedHashMap;
import java.util.List;
import org.slf4j.Logger;
import org.slf4j.LoggerFactory;
import org.springframework.beans.factory.annotation.Autowired;
import org.springframework.core.env.Environment;
import org.springframework.stereotype.Service;

/** Retain LavaSrc search and encoding, replacing only its finite-track HTTP playback. */
@Service
public final class YtdlpSource extends YtdlpAudioSourceManager {
  private static final Logger log = LoggerFactory.getLogger(YtdlpSource.class);
  static final Duration LOAD_TIMEOUT = Duration.ofSeconds(15);
  static final Duration PLAYLIST_TIMEOUT = Duration.ofSeconds(60);
  static final Duration PLAYBACK_TIMEOUT = Duration.ofSeconds(20);

  private record PreparedAudio(JsonBrowser json, long expires) {}

  private final LinkedHashMap<String, PreparedAudio> prepared = new LinkedHashMap<>();

  @Autowired
  public YtdlpSource(Environment environment) {
    super(
        environment.getProperty("plugins.lavasrc.ytdlp.path", "yt-dlp"),
        environment.getProperty("plugins.lavasrc.ytdlp.searchLimit", Integer.class, 1),
        environment.getProperty("plugins.lavasrc.ytdlp.mixPlaylistLoadLimit", Integer.class, 25),
        environment.getProperty("plugins.lavasrc.ytdlp.playlistLoadLimit", Integer.class, 100),
        arguments(environment, "customLoadArgs", null),
        arguments(environment, "customPlaybackArgs", defaultPlaybackArgs()));
  }

  public YtdlpSource(String path) {
    super(path, 1, null, defaultPlaybackArgs());
  }

  private static String[] defaultPlaybackArgs() {
    return new String[] {
      "-q", "--no-warnings", "-f", "bestaudio[protocol=https]/best[protocol=https][ext=mp4]", "-J"
    };
  }

  private static String[] arguments(Environment environment, String setting, String[] fallback) {
    var args = new ArrayList<String>();
    for (int i = 0; i < 100; i++) {
      String arg = environment.getProperty("plugins.lavasrc.ytdlp." + setting + "[" + i + "]");
      if (arg == null) break;
      args.add(arg);
    }
    return args.isEmpty() ? fallback : args.toArray(String[]::new);
  }

  private AudioTrack adapt(AudioTrack track) {
    return new YtdlpTrack((ExtendedAudioTrack) track, this);
  }

  @Override
  public AudioTrack parseVideo(JsonBrowser json) {
    return adapt(super.parseVideo(json));
  }

  @Override
  public AudioTrack decodeTrack(AudioTrackInfo info, DataInput input) throws IOException {
    return adapt(super.decodeTrack(info, input));
  }

  JsonBrowser extract(String uri) throws IOException, InterruptedException {
    synchronized (prepared) {
      var ready = prepared.remove(uri);
      if (ready != null && ready.expires() > System.nanoTime()) return ready.json();
    }
    return extractFresh(uri);
  }

  /** Resolve only the next queued track, retaining no media and no account state. */
  public void prepare(String uri) throws IOException, InterruptedException {
    synchronized (prepared) {
      var ready = prepared.get(uri);
      if (ready != null && ready.expires() > System.nanoTime()) return;
    }
    var json = extractFresh(uri);
    long delay = YtdlpTrack.availabilityDelay(json, System.currentTimeMillis());
    if (delay > 0) Thread.sleep(delay);
    synchronized (prepared) {
      long now = System.nanoTime();
      prepared.entrySet().removeIf(entry -> entry.getValue().expires() <= now);
      prepared.put(uri, new PreparedAudio(json, now + Duration.ofMinutes(2).toNanos()));
      while (prepared.size() > 128) prepared.remove(prepared.keySet().iterator().next());
    }
  }

  private JsonBrowser extractFresh(String uri) throws IOException, InterruptedException {
    var args = new ArrayList<>(List.of(getPath()));
    args.addAll(List.of(getCustomPlaybackArgs()));
    args.add("--no-playlist");
    args.add(uri);
    return run(args, PLAYBACK_TIMEOUT, uri);
  }

  @Override
  public AudioItem getItem(String identifier) throws IOException {
    var args = new ArrayList<>(List.of(getPath()));
    args.addAll(List.of(getCustomLoadArgs()));
    if (identifier.contains("list=")) {
      args.add("--playlist-items");
      args.add(
          "1:"
              + (identifier.contains("list=RD")
                  ? getMixPlaylistLoadLimit()
                  : getPlaylistLoadLimit()));
    }
    args.add(identifier);
    try {
      var json =
          run(args, identifier.contains("list=") ? PLAYLIST_TIMEOUT : LOAD_TIMEOUT, identifier);
      return switch (json.get("_type").text()) {
        case "playlist" -> parsePlaylist(json);
        case "video" -> {
          json.put("url", json.get("webpage_url").text());
          yield parseVideo(json);
        }
        default -> null;
      };
    } catch (InterruptedException error) {
      Thread.currentThread().interrupt();
      throw new IOException("yt-dlp metadata request was cancelled.", error);
    }
  }

  private JsonBrowser run(List<String> arguments, Duration timeout, String identifier)
      throws IOException, InterruptedException {
    long started = System.nanoTime();
    try {
      return YtdlpProcess.run(arguments, timeout);
    } catch (IOException error) {
      log.warn(
          "yt-dlp failed for {} after {} ms: {}",
          identifier,
          Duration.ofNanos(System.nanoTime() - started).toMillis(),
          error.getMessage());
      throw error;
    }
  }
}
