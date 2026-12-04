package io.github.john9474.dizzybot.soundcloud;

import com.sedmelluq.discord.lavaplayer.player.AudioPlayerManager;
import com.sedmelluq.discord.lavaplayer.source.soundcloud.*;
import com.sedmelluq.discord.lavaplayer.tools.FriendlyException;
import com.sedmelluq.discord.lavaplayer.tools.JsonBrowser;
import com.sedmelluq.discord.lavaplayer.tools.io.HttpClientTools;
import com.sedmelluq.discord.lavaplayer.tools.io.HttpInterface;
import com.sedmelluq.discord.lavaplayer.tools.io.HttpInterfaceManager;
import com.sedmelluq.discord.lavaplayer.track.*;
import java.io.DataInput;
import java.io.IOException;
import java.util.List;
import java.util.regex.Pattern;
import org.slf4j.Logger;
import org.slf4j.LoggerFactory;
import org.springframework.beans.factory.annotation.Autowired;
import org.springframework.beans.factory.annotation.Value;
import org.springframework.stereotype.Service;

/** Use the public Lavalink source-plugin API and LavaPlayer's existing SoundCloud loaders. */
@Service
public final class SoundCloudSource extends SoundCloudAudioSourceManager {
  private static final Logger log = LoggerFactory.getLogger(SoundCloudSource.class);
  private static final Pattern SINGLE_TRACK_LINK =
      Pattern.compile(
          "https?://(?:(?:www\\.|m\\.)?soundcloud\\.com/[\\w-]+/[\\w-]+"
              + "|(?:on\\.soundcloud\\.com|soundcloud\\.app\\.goo\\.gl)/[\\w-]+)/?(?:\\?.*)?");
  private final SoundCloudDataReader reader;
  // The upstream API filter adds client_id to requests. Signed URLs on the new
  // soundcloud.cloud CDN must be fetched verbatim or the signature is rejected.
  private final HttpInterfaceManager media = HttpClientTools.createCookielessThreadLocalManager();

  @Autowired
  public SoundCloudSource(
      @Value("${lavalink.server.soundcloudSearchEnabled:true}") boolean allowSearch,
      @Value("${lavalink.server.soundcloudFilterOutPreviewTracks:true}") boolean filterPreviews) {
    this(
        allowSearch,
        filterPreviews,
        new DefaultSoundCloudDataReader(),
        new DefaultSoundCloudDataLoader(),
        new AacFormatHandler());
  }

  SoundCloudSource(
      boolean allowSearch,
      boolean filterPreviews,
      SoundCloudDataReader reader,
      SoundCloudDataLoader loader,
      SoundCloudFormatHandler formats) {
    super(
        allowSearch,
        reader,
        loader,
        formats,
        new DefaultSoundCloudPlaylistLoader(loader, reader, formats),
        filterPreviews);
    this.reader = reader;
  }

  private AudioTrack adapt(AudioTrack track) {
    return track.getIdentifier().startsWith(AacFormatHandler.PREFIX)
        ? new SoundCloudAacTrack(track.getInfo(), this)
        : track;
  }

  @Override
  public AudioItem loadItem(AudioPlayerManager manager, AudioReference reference) {
    try {
      return adaptItem(super.loadItem(manager, reference));
    } catch (UnavailablePublicTrack unavailable) {
      if (!SINGLE_TRACK_LINK.matcher(reference.identifier).matches()) {
        throw unavailable;
      }
      AudioTrack match = SoundCloudTrackFallback.find(manager, unavailable.info);
      if (match == null) {
        throw new FriendlyException(
            "SoundCloud has no supported full stream for this track, and no matching audio was"
                + " found elsewhere.",
            FriendlyException.Severity.COMMON,
            unavailable.getCause());
      }
      log.info(
          "Matched unavailable SoundCloud track {} on {}",
          unavailable.info.uri,
          match.getSourceManager().getSourceName());
      return match;
    }
  }

  @Override
  protected AudioTrack loadFromTrackData(JsonBrowser data) {
    try {
      return super.loadFromTrackData(data);
    } catch (AacFormatHandler.UnsupportedFormat error) {
      if (!"public".equals(data.get("sharing").text())) throw error;
      throw new UnavailablePublicTrack(reader.readTrackInfo(data, reader.readTrackId(data)), error);
    }
  }

  private static final class UnavailablePublicTrack extends RuntimeException {
    final AudioTrackInfo info;

    UnavailablePublicTrack(AudioTrackInfo info, AacFormatHandler.UnsupportedFormat cause) {
      super(cause);
      this.info = info;
    }
  }

  AudioItem adaptItem(AudioItem item) {
    if (item instanceof AudioTrack track) {
      return adapt(track);
    }
    if (item instanceof AudioPlaylist playlist) {
      List<AudioTrack> tracks = playlist.getTracks().stream().map(this::adapt).toList();
      AudioTrack selectedTrack = playlist.getSelectedTrack();
      int selected = selectedTrack == null ? -1 : playlist.getTracks().indexOf(selectedTrack);
      return new BasicAudioPlaylist(
          playlist.getName(),
          tracks,
          selected < 0 ? null : tracks.get(selected),
          playlist.isSearchResult());
    }
    return item;
  }

  @Override
  public AudioTrack decodeTrack(AudioTrackInfo info, DataInput input) {
    return adapt(super.decodeTrack(info, input));
  }

  HttpInterface getMediaInterface() {
    return media.getInterface();
  }

  @Override
  public void shutdown() {
    super.shutdown();
    try {
      media.close();
    } catch (IOException error) {
      throw new IllegalStateException("Could not close SoundCloud media client.", error);
    }
  }
}
