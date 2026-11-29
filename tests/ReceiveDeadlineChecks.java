package bridge.rpc;

import java.io.IOException;
import java.net.URI;
import java.net.http.HttpClient;
import java.net.http.HttpRequest;
import java.net.http.HttpResponse;
import java.net.http.HttpTimeoutException;
import java.time.Duration;
import java.util.concurrent.CountDownLatch;
import java.util.concurrent.TimeUnit;

/** Exercise the server receive timer with an ordinary POST and a delayed fixture reader. */
public final class ReceiveDeadlineChecks {
    public static void main(String[] args) throws Exception {
        var releaseReader = new CountDownLatch(1);
        var readerFinished = new CountDownLatch(1);
        try (var service = ControlHttp.listen(0, exchange -> {
            if (exchange.getRequestMethod().equals("POST")) {
                try {
                    if (!releaseReader.await(20, TimeUnit.SECONDS)) throw new IOException("reader deadline");
                    exchange.getRequestBody().readAllBytes();
                } catch (InterruptedException stopped) {
                    Thread.currentThread().interrupt();
                } finally {
                    readerFinished.countDown();
                }
                return;
            }
            ControlHttp.reply(exchange, 200, ControlHttp.JSON.createObjectNode());
        })) {
            var client = HttpClient.newHttpClient();
            var origin = URI.create("http://127.0.0.1:" + service.port() + "/");
            var request = HttpRequest.newBuilder(origin).timeout(Duration.ofSeconds(17))
                    .POST(HttpRequest.BodyPublishers.ofString("sample")).build();
            long started = System.nanoTime();
            try {
                client.send(request, HttpResponse.BodyHandlers.discarding());
                throw new AssertionError("delayed request stayed open");
            } catch (HttpTimeoutException watchdog) {
                throw new AssertionError("client deadline reached before server receive deadline", watchdog);
            } catch (IOException closedByServer) {
                long elapsed = Duration.ofNanos(System.nanoTime() - started).toMillis();
                if (elapsed < 8500 || elapsed > 16000) throw new AssertionError("unexpected deadline: " + elapsed);
            } finally {
                releaseReader.countDown();
            }
            if (!readerFinished.await(3, TimeUnit.SECONDS)) throw new AssertionError("reader did not finish");
            var next = HttpRequest.newBuilder(origin).timeout(Duration.ofSeconds(3)).build();
            if (client.send(next, HttpResponse.BodyHandlers.discarding()).statusCode() != 200) {
                throw new AssertionError("normal request after deadline failed");
            }
            System.out.println("PASS default HTTP receive deadline closes the exchange; next request succeeds");
        } finally {
            releaseReader.countDown();
        }
    }
}
