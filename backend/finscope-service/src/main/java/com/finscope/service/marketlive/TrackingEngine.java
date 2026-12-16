package com.finscope.service.marketlive;

import com.finscope.common.enums.marketlive.FollowState;
import com.finscope.domain.marketlive.LivePanel.Signal;
import com.finscope.domain.marketlive.PulseTrack;
import com.finscope.domain.marketlive.PulseTrack.Outcome;
import com.finscope.service.marketlive.PulseEngine.Series;

import java.util.ArrayList;
import java.util.Comparator;
import java.util.List;
import java.util.EnumMap;
import java.util.TreeSet;
import java.util.Map;

import static com.finscope.common.enums.marketlive.FollowState.*;
import static com.finscope.domain.marketlive.MinuteLine.*;
import static com.finscope.service.marketlive.PulseEngine.*;

final class TrackingEngine {
    private static final int PAGE_SIZE = 50;
    private final PulseEngine engine;

    static PulseTrack.Page filter(List<PulseTrack> tracks, String query, String phase, FollowState state, int page) {
        var phases = new TreeSet<String>();
        var counts = new EnumMap<FollowState, Integer>(FollowState.class);
        var matches = new ArrayList<PulseTrack>();
        for (var track : tracks) {
            phases.add(track.phase());
            if (!phase.isEmpty() && !phase.equals(track.phase())) {
                continue;
            }
            if (!track.name().contains(query) && !track.code().contains(query)) {
                continue;
            }
            counts.merge(track.state(), 1, Integer::sum);
            if (state == null || track.state() == state) {
                matches.add(track);
            }
        }
        int pages = Math.max(1, Math.ceilDiv(matches.size(), PAGE_SIZE));
        int current = Math.min(page, pages);
        int first = (current - 1) * PAGE_SIZE;
        return new PulseTrack.Page(current, pages, matches.size(),
                matches.subList(first, Math.min(first + PAGE_SIZE, matches.size())), counts, List.copyOf(phases));
    }

    TrackingEngine(PulseEngine engine) {
        this.engine = engine;
    }

    List<PulseTrack> read(int end, int span) {
        Map<String, Signal> previous = Map.of();
        var tracks = new ArrayList<PulseTrack>();
        for (int t = OPEN + span; t <= end; t++) {
            if (!tradingMinute(t)) {
                continue;
            }
            var events = engine.cut(t, span).events();
            for (Signal event : events.values()) {
                var prior = previous.get(event.code());
                if (prior == null || !prior.phase().equals(event.phase())) {
                    tracks.add(track(event, t, end));
                }
            }
            previous = events;
        }
        tracks.sort(Comparator.comparingInt(PulseTrack::minute).reversed()
                .thenComparingDouble(e -> -Math.abs(e.move())).thenComparing(PulseTrack::code));
        return List.copyOf(tracks);
    }

    private PulseTrack track(Signal event, int t, int end) {
        var s = engine.all.get(event.code());
        int atFive = after(t, 5);
        int atFifteen = after(t, 15);
        var five = outcome(s, t, atFive, end);
        var fifteen = outcome(s, t, atFifteen, end);
        var close = outcome(s, t, CLOSE, end);
        var state = atFifteen > CLOSE ? LATE : atFifteen > end ? PENDING : classify(event.move(), five, fifteen);
        return new PulseTrack(t, event.code(), event.name(), event.phase(), event.move(), state, five, fifteen, close);
    }

    private int after(int t, int slots) {
        return t <= BREAK && t + slots > BREAK ? t + slots + RESUME - BREAK : t + slots;
    }

    private Outcome outcome(Series series, int t, int target, int end) {
        if (target > end || target == t) {
            return null;
        }
        Double move = change(series, t, target);
        if (move == null) {
            return null;
        }
        Double index = change(engine.all.get(BENCHMARK), t, target);
        return new Outcome(round(move), index == null ? null : round(move - index));
    }

    // A forward observation may span lunch. Require both uninterrupted trading segments.
    private Double change(Series s, int t, int target) {
        if (s == null) {
            return null;
        }
        if (t <= BREAK && target > RESUME) {
            if (s.run[BREAK] <= BREAK - t || s.run[target] < target - RESUME) {
                return null;
            }
        } else if (s.run[target] <= target - t) {
            return null;
        }
        return (s.prices[target] / s.prices[t] - 1) * 100;
    }

    static FollowState classify(double move, Outcome five, Outcome fifteen) {
        if (five == null || fifteen == null) {
            return INCOMPLETE;
        }
        double first = Math.signum(move) * five.move();
        double later = Math.signum(move) * fifteen.move();
        double threshold = Math.max(.05, Math.abs(move) * .25);
        if (later <= -threshold) {
            return REVERSED;
        }
        if (first >= threshold && later < first / 2) {
            return FADED;
        }
        if (later >= threshold) {
            return first >= threshold ? EXTENDED : RESTARTED;
        }
        return BRIEF;
    }
}
