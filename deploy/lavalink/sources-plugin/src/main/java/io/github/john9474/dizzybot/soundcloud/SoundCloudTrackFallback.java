package io.github.john9474.dizzybot.soundcloud;

import com.sedmelluq.discord.lavaplayer.player.AudioPlayerManager;
import com.sedmelluq.discord.lavaplayer.track.AudioPlaylist;
import com.sedmelluq.discord.lavaplayer.track.AudioReference;
import com.sedmelluq.discord.lavaplayer.track.AudioTrack;
import com.sedmelluq.discord.lavaplayer.track.AudioTrackInfo;
import java.text.Normalizer;
import java.util.List;
import java.util.Locale;
import java.util.regex.Pattern;
import org.slf4j.Logger;
import org.slf4j.LoggerFactory;

/** Search direct audio sources so the fallback cannot resolve back to SoundCloud. */
final class SoundCloudTrackFallback {
  private static final Logger log = LoggerFactory.getLogger(SoundCloudTrackFallback.class);
  private static final long DURATION_TOLERANCE_MS = 10_000;
  private static final Pattern ALTERNATE_VERSION =
      Pattern.compile("\\b(cover|karaoke|instrumental|live|remix|nightcore|sped up|slowed)\\b");
  private static final List<Provider> PROVIDERS =
      List.of(new Provider("ytsearch:", "youtube"), new Provider("bcsearch:", "bandcamp"));

  private record Provider(String prefix, String source) {}

  private SoundCloudTrackFallback() {}

  static AudioTrack find(AudioPlayerManager manager, AudioTrackInfo original) {
    String[] titleParts = normalize(original.title).split(" feat ", 2);
    String title = titleParts[0];
    String feature = titleParts.length == 2 ? " feat " + titleParts[1] + " " : "";
    String artist = normalize(original.author);
    if (title.isEmpty() || artist.isEmpty() || original.length <= 0) return null;

    for (var provider : PROVIDERS) {
      try {
        var item =
            manager.loadItemSync(
                new AudioReference(
                    provider.prefix() + original.author + " " + original.title, null));
        List<AudioTrack> candidates;
        if (item instanceof AudioTrack track) {
          candidates = List.of(track);
        } else if (item instanceof AudioPlaylist playlist && playlist.isSearchResult()) {
          candidates = playlist.getTracks();
        } else {
          continue;
        }
        for (var track : candidates) {
          if (provider.source().equals(track.getSourceManager().getSourceName())
              && matches(track.getInfo(), title, artist, feature, original.length)) {
            return track;
          }
        }
      } catch (RuntimeException error) {
        log.debug("Could not search {} for unavailable SoundCloud track", provider.source(), error);
      }
    }
    return null;
  }

  private static boolean matches(
      AudioTrackInfo candidate, String title, String artist, String feature, long length) {
    if (candidate.isStream
        || candidate.length <= 0
        || Math.abs(candidate.length - length) > DURATION_TOLERANCE_MS) return false;

    String candidateTitle = " " + normalize(candidate.title) + " ";
    String titlePhrase = " " + title + " ";
    String artistPhrase = " " + artist + " ";
    if (!candidateTitle.contains(titlePhrase)
        || !candidateTitle.contains(feature)
        || !(candidateTitle.contains(artistPhrase)
            || (" " + normalize(candidate.author) + " ").contains(artistPhrase))) return false;

    String extraTitle = candidateTitle.replace(titlePhrase, " ").replace(artistPhrase, " ");
    return !ALTERNATE_VERSION.matcher(extraTitle).find();
  }

  private static String normalize(String text) {
    if (text == null) return "";
    return Normalizer.normalize(text, Normalizer.Form.NFD)
        .toLowerCase(Locale.ROOT)
        .replaceAll("\\p{M}", "")
        .replaceAll("[^\\p{L}\\p{N}]+", " ")
        .replaceAll("\\b(?:ft|featuring)\\b", "feat")
        .strip();
  }
}
