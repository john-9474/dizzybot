package io.github.john9474.dizzybot.youtube;

import com.github.topi314.lavasrc.ExtendedAudioTrack;
import com.github.topi314.lavasrc.ytdlp.YtdlpAudioSourceManager;
import com.github.topi314.lavasrc.ytdlp.YtdlpAudioTrack;
import com.sedmelluq.discord.lavaplayer.tools.JsonBrowser;
import com.sedmelluq.discord.lavaplayer.track.AudioItem;
import com.sedmelluq.discord.lavaplayer.track.AudioPlaylist;
import com.sedmelluq.discord.lavaplayer.track.AudioTrack;
import com.sedmelluq.discord.lavaplayer.track.AudioTrackInfo;
import com.sedmelluq.discord.lavaplayer.track.BasicAudioPlaylist;
import com.sedmelluq.discord.lavaplayer.track.InternalAudioTrack;
import java.io.DataInput;
import java.io.IOException;
import java.time.Duration;
import java.util.ArrayList;
import java.util.List;
import java.util.function.Consumer;
import java.util.function.Function;
import org.apache.http.client.config.RequestConfig;
import org.apache.http.impl.client.HttpClientBuilder;
import org.slf4j.Logger;
import org.slf4j.LoggerFactory;
import org.springframework.beans.factory.annotation.Autowired;
import org.springframework.core.env.Environment;
import org.springframework.stereotype.Service;

/** Retain LavaSrc encoding, with native YouTube loading and bounded yt-dlp fallback. */
@Service
public final class YtdlpSource extends YtdlpAudioSourceManager {
  private static final Logger log = LoggerFactory.getLogger(YtdlpSource.class);
  static final Duration LOAD_TIMEOUT = Duration.ofSeconds(15);
  static final Duration PLAYLIST_TIMEOUT = Duration.ofSeconds(60);
  static final Duration PLAYBACK_TIMEOUT = Duration.ofSeconds(20);

  private final NativeYoutube nativeYoutube;

  @Autowired
  public YtdlpSource(Environment environment) {
    super(
        environment.getProperty("plugins.lavasrc.ytdlp.path", "yt-dlp"),
        environment.getProperty("plugins.lavasrc.ytdlp.searchLimit", Integer.class, 1),
        environment.getProperty("plugins.lavasrc.ytdlp.mixPlaylistLoadLimit", Integer.class, 25),
        environment.getProperty("plugins.lavasrc.ytdlp.playlistLoadLimit", Integer.class, 100),
        arguments(environment, "customLoadArgs", null),
        arguments(environment, "customPlaybackArgs", defaultPlaybackArgs()));
    nativeYoutube = new NativeYoutube();
  }

  public YtdlpSource(String path) {
    this(path, new NativeYoutube());
  }

  YtdlpSource(String path, NativeYoutube nativeYoutube) {
    super(path, 1, null, defaultPlaybackArgs());
    this.nativeYoutube = nativeYoutube;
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
    var args = new ArrayList<>(List.of(getPath()));
    args.addAll(List.of(getCustomPlaybackArgs()));
    args.add("--no-playlist");
    args.add(uri);
    return run(args, PLAYBACK_TIMEOUT, uri);
  }

  @Override
  public AudioItem getItem(String identifier) throws IOException {
    if (nativeYoutube != null && !identifier.contains("list=")) {
      try {
        String nativeIdentifier = identifier.replaceFirst("^ytsearch\\d+:", "ytsearch:");
        var item = nativeYoutube.load(nativeIdentifier);
        if (item instanceof AudioTrack track) return adaptNative(track);
        if (item instanceof AudioPlaylist playlist) {
          var tracks =
              playlist.getTracks().stream().limit(getSearchLimit()).map(this::adaptNative).toList();
          return new BasicAudioPlaylist(
              playlist.getName(), tracks, null, playlist.isSearchResult());
        }
        if (item != null) return item;
      } catch (RuntimeException error) {
        if (Thread.currentThread().isInterrupted()) throw error;
        log.debug("Native YouTube metadata failed for {}; using yt-dlp", identifier, error);
      }
    }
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

  private AudioTrack adaptNative(AudioTrack track) {
    return adapt(new YtdlpAudioTrack(track.getInfo(), null, null, null, null, null, false, this));
  }

  InternalAudioTrack nativeTrack(AudioTrackInfo info) {
    return nativeYoutube != null ? nativeYoutube.track(info) : null;
  }

  @Override
  public void configureRequests(Function<RequestConfig, RequestConfig> configurator) {
    super.configureRequests(configurator);
    if (nativeYoutube != null) nativeYoutube.configureRequests(configurator);
  }

  @Override
  public void configureBuilder(Consumer<HttpClientBuilder> configurator) {
    super.configureBuilder(configurator);
    if (nativeYoutube != null) nativeYoutube.configureBuilder(configurator);
  }

  @Override
  public void shutdown() {
    if (nativeYoutube != null) nativeYoutube.shutdown();
    super.shutdown();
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
