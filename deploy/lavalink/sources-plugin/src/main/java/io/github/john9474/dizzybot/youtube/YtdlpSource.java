package io.github.john9474.dizzybot.youtube;

import com.github.topi314.lavasrc.ExtendedAudioTrack;
import com.github.topi314.lavasrc.ytdlp.YtdlpAudioSourceManager;
import com.sedmelluq.discord.lavaplayer.tools.JsonBrowser;
import com.sedmelluq.discord.lavaplayer.track.AudioTrack;
import com.sedmelluq.discord.lavaplayer.track.AudioTrackInfo;
import java.io.DataInput;
import java.io.IOException;
import java.nio.charset.StandardCharsets;
import java.util.ArrayList;
import java.util.List;
import org.springframework.beans.factory.annotation.Autowired;
import org.springframework.core.env.Environment;
import org.springframework.stereotype.Service;

/** Retain LavaSrc search and encoding, replacing only its finite-track HTTP playback. */
@Service
public final class YtdlpSource extends YtdlpAudioSourceManager {
  @Autowired
  public YtdlpSource(Environment environment) {
    super(
        environment.getProperty("plugins.lavasrc.ytdlp.path", "yt-dlp"),
        environment.getProperty("plugins.lavasrc.ytdlp.searchLimit", Integer.class, 10),
        environment.getProperty("plugins.lavasrc.ytdlp.mixPlaylistLoadLimit", Integer.class, 25),
        environment.getProperty("plugins.lavasrc.ytdlp.playlistLoadLimit", Integer.class, 100),
        arguments(environment, "customLoadArgs", null),
        arguments(environment, "customPlaybackArgs", defaultPlaybackArgs()));
  }

  public YtdlpSource(String path) {
    super(path, 10, null, defaultPlaybackArgs());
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
    args.add(uri);
    var process = new ProcessBuilder(args).redirectErrorStream(true).start();
    try {
      String output = new String(process.getInputStream().readAllBytes(), StandardCharsets.UTF_8);
      if (process.waitFor() != 0) {
        throw new IOException("yt-dlp could not extract audio: " + output);
      }
      return JsonBrowser.parse(output);
    } finally {
      process.destroyForcibly();
    }
  }
}
