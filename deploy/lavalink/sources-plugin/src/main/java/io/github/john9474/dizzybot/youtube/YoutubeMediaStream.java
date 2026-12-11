package io.github.john9474.dizzybot.youtube;

import com.sedmelluq.discord.lavaplayer.tools.JsonBrowser;
import com.sedmelluq.discord.lavaplayer.tools.Units;
import com.sedmelluq.discord.lavaplayer.tools.io.HttpInterface;
import com.sedmelluq.discord.lavaplayer.tools.io.PersistentHttpStream;
import java.io.EOFException;
import java.io.IOException;
import java.io.InputStream;
import java.net.URI;
import org.apache.http.HttpResponse;
import org.apache.http.client.methods.HttpGet;

/** Bounded Range headers, including offset zero; never rewrite a signed media URL. */
final class YoutubeMediaStream extends PersistentHttpStream {
  static final long CHUNK_SIZE = 1024 * 1024;
  private final JsonBrowser headers;
  private long rangeEnd = -1;

  YoutubeMediaStream(HttpInterface http, URI uri, long length, JsonBrowser headers) {
    super(http, uri, length > 0 ? length : Units.CONTENT_LENGTH_UNKNOWN);
    this.headers = headers;
  }

  @Override
  protected HttpGet getConnectRequest() {
    var request = new HttpGet(contentUrl);
    if (headers.isMap()) {
      for (String key : headers.keys()) {
        // Range belongs to this reader, and connection framing belongs to HttpClient.
        if (key.equalsIgnoreCase("User-Agent")
            || key.equalsIgnoreCase("Referer")
            || key.equalsIgnoreCase("Origin")
            || key.equalsIgnoreCase("Accept")
            || key.equalsIgnoreCase("Accept-Language")) {
          request.setHeader(key, headers.get(key).text());
        }
      }
    }
    rangeEnd = position + CHUNK_SIZE - 1;
    if (contentLength != Units.CONTENT_LENGTH_UNKNOWN) {
      rangeEnd = Math.min(rangeEnd, contentLength - 1);
    }
    request.setHeader("Range", "bytes=" + position + "-" + rangeEnd);
    return request;
  }

  @Override
  public InputStream createContentInputStream(HttpResponse response) throws IOException {
    var range = response.getFirstHeader("Content-Range");
    if (response.getStatusLine().getStatusCode() != 206 || range == null) {
      throw new IOException("YouTube media server did not honour the byte range.");
    }
    var match =
        java.util.regex.Pattern.compile("bytes (\\d+)-(\\d+)/(\\d+)").matcher(range.getValue());
    if (!match.matches() || Long.parseLong(match.group(1)) != position) {
      throw new IOException("YouTube media server returned an invalid byte range.");
    }
    rangeEnd = Long.parseLong(match.group(2));
    contentLength = Long.parseLong(match.group(3));
    if (rangeEnd < position || rangeEnd >= contentLength || rangeEnd - position >= CHUNK_SIZE) {
      throw new IOException("YouTube media server returned an invalid byte range length.");
    }
    return super.createContentInputStream(response);
  }

  private boolean prepareRange() throws IOException {
    if (contentLength != Units.CONTENT_LENGTH_UNKNOWN && position >= contentLength) return false;
    if (rangeEnd >= 0 && position > rangeEnd) close();
    return true;
  }

  @Override
  public int read() throws IOException {
    byte[] single = new byte[1];
    return read(single, 0, 1) < 0 ? -1 : single[0] & 0xff;
  }

  @Override
  protected int internalRead(byte[] bytes, int offset, int length, boolean reconnect)
      throws IOException {
    if (length == 0) return 0;
    if (!prepareRange()) return -1;
    int result = super.internalRead(bytes, offset, length, reconnect);
    if (result < 0) throw new EOFException("YouTube media range ended prematurely.");
    return result;
  }

  @Override
  protected long internalSkip(long count, boolean reconnect) throws IOException {
    if (count <= 0 || !prepareRange()) return 0;
    connect(false);
    return super.internalSkip(Math.min(count, rangeEnd - position + 1), reconnect);
  }

  @Override
  public boolean canSeekHard() {
    return true;
  }
}
