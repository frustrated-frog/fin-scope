package com.finscope.service.marketlive;

import com.finscope.common.enums.marketlive.NewsTiming;
import com.finscope.domain.marketlive.MinuteSample;
import com.finscope.domain.marketlive.PulseHeadline.Mark;
import com.finscope.domain.marketlive.PulseHeadline.Match;
import com.finscope.domain.marketlive.PulseHeadline.Mention;
import com.finscope.domain.marketlive.PulseNews;
import com.finscope.domain.marketlive.PulseNews.*;
import com.finscope.domain.marketlive.PulseTrack;

import java.time.LocalDate;
import java.time.LocalDateTime;
import java.time.temporal.ChronoUnit;
import java.util.ArrayList;
import java.util.HashMap;
import java.util.List;
import java.util.Map;
import java.util.NavigableMap;
import java.util.TreeMap;

import static com.finscope.common.enums.marketlive.NewsTiming.*;
import static com.finscope.domain.marketlive.MinuteLine.*;
import static com.finscope.service.marketlive.PulseEngine.*;
import static com.finscope.service.marketlive.TrackingEngine.after;

final class NewsResponse {
    private static final int MIN_DAYS = 5;
    private static final int RANGE = 30;
    private final PulseEngine engine;
    private final TrackingEngine tracking;
    private final Map<String, NavigableMap<Integer, Trigger>> events = new HashMap<>();
    private final Map<String, Map<String, History>> history = new HashMap<>();

    NewsResponse(PulseEngine engine, List<PulseTrack> tracks) {
        this.engine = engine;
        tracking = new TrackingEngine(engine);
        for (var row : tracks) {
            events.computeIfAbsent(row.code(), k -> new TreeMap<>())
                    .put(row.minute(), new Trigger(row.minute(), row.phase(), row.move()));
        }
    }

    static String subject(Match match, Mention mention) {
        return match.kind() + "/" + mention.topic();
    }

    static List<Mark> marks(LocalDate day, List<Match> matches) {
        return matches.stream().flatMap(m -> m.mentions().stream().map(link ->
                new Mark(day, link.code(), subject(m, link), m.anchor()))).toList();
    }

    PulseNews read(int end, int span, int scanned, boolean truncated, List<Match> matches) {
        var stories = new ArrayList<Story>();
        for (var match : matches) {
            var h = match.headline();
            var links = match.mentions().stream().map(m -> link(match, m, end, span)).toList();
            stories.add(new Story(h.id(), h.source(), h.title(), h.url(), match.kind(),
                    stamp(h.published()), stamp(h.seen()), stamp(h.visible()), match.anchor(), links));
        }
        return new PulseNews(scanned, truncated, stories);
    }

    private String stamp(LocalDateTime time) {
        return time == null ? null : time.truncatedTo(ChronoUnit.SECONDS).toString();
    }

    private Link link(Match match, Mention mention, int end, int span) {
        int anchor = match.anchor();
        var series = engine.all.get(mention.code());
        int open = anchor <= BREAK ? OPEN : RESUME + 1;
        int close = anchor <= BREAK ? BREAK : CLOSE;
        int left = Math.max(open, anchor - RANGE);
        int right = Math.min(Math.min(end, close), anchor + RANGE);
        var tape = events.get(mention.code());
        var prior = tape == null ? null : tape.lowerEntry(anchor);
        var next = tape == null ? null : tape.ceilingEntry(anchor);
        Trigger previous = prior != null && prior.getKey() >= left ? prior.getValue() : null;
        Trigger following = next != null && next.getKey() <= right ? next.getValue() : null;
        var timing = timing(series, anchor, span, left, right, close, previous, following);
        var reference = history.getOrDefault(mention.code(), Map.of()).get(subject(match, mention));
        return new Link(mention, timing, previous, following,
                anchor - 5 < open ? null : tracking.outcome(series, anchor - 5, anchor, end),
                tracking.outcome(series, anchor, after(anchor, 5), end),
                tracking.outcome(series, anchor, after(anchor, 15), end),
                tracking.outcome(series, anchor, after(anchor, 30), end),
                reference == null ? new History(0, MIN_DAYS, null, null, null) : reference);
    }

    private NewsTiming timing(Series series, int anchor, int span, int left, int right, int close,
                              Trigger prior, Trigger next) {
        if (series.prices[anchor] == 0) {
            return MISSING;
        }
        if (prior != null) {
            return PRICE_FIRST;
        }
        int through = next == null ? right : next.minute();
        if (series.run[through] <= through - left) {
            return MISSING;
        }
        if (next != null) {
            if (next.minute() == anchor) {
                return SAME_MINUTE;
            }
            return next.minute() - span < anchor ? OVERLAP : NEWS_FIRST;
        }
        if (right == anchor + RANGE) {
            return QUIET;
        }
        return right == close ? SHORT_SESSION : WAITING;
    }

    // One observation per archived day, code and subject. Never count multiple headlines as independent days.
    void compare(List<Mark> marks, Map<LocalDate, Map<String, MinuteSample>> days) {
        Map<String, Map<String, List<double[]>>> samples = new HashMap<>();
        for (var mark : marks) {
            var tape = days.get(mark.day());
            int start = MinuteSample.slot(mark.anchor());
            if (tape == null || start + 15 >= MinuteSample.SLOTS) {
                continue;
            }
            Double move = change(tape.get(mark.code()), start);
            Double benchmark = change(tape.get(BENCHMARK), start);
            if (move != null && benchmark != null) {
                samples.computeIfAbsent(mark.code(), k -> new HashMap<>())
                        .computeIfAbsent(mark.subject(), k -> new ArrayList<>()).add(new double[]{move, move - benchmark});
            }
        }
        samples.forEach((code, subjects) -> subjects.forEach((key, pairs) ->
                history.computeIfAbsent(code, k -> new HashMap<>()).put(key, summarize(pairs))));
    }

    private Double change(MinuteSample line, int start) {
        if (line == null) {
            return null;
        }
        for (int i = start; i <= start + 15; i++) {
            if (line.prices()[i] <= 0) {
                return null;
            }
        }
        return 100 * (line.prices()[start + 15] / line.prices()[start] - 1);
    }

    private History summarize(List<double[]> pairs) {
        int n = pairs.size();
        if (n < MIN_DAYS) {
            return new History(n, MIN_DAYS, null, null, null);
        }
        int up = (int) pairs.stream().filter(p -> p[0] > 0).count();
        return new History(n, MIN_DAYS, up, median(pairs, 0), median(pairs, 1));
    }

    private double median(List<double[]> pairs, int column) {
        var values = pairs.stream().mapToDouble(p -> p[column]).sorted().toArray();
        return round((values[(values.length - 1) / 2] + values[values.length / 2]) / 2);
    }
}
