package com.finscope.service.marketlive;

import java.time.LocalDate;
import java.time.LocalDateTime;

import static com.finscope.domain.marketlive.MinuteLine.*;

record LiveSession(LocalDate day, int minute, String label, boolean polling) {
    static LocalDate reference(LocalDateTime now) {
        return now.getHour() * 60 + now.getMinute() < OPEN ? now.toLocalDate() : now.toLocalDate().plusDays(1);
    }

    static LiveSession at(LocalDateTime now, LocalDate day) {
        int minute = now.getHour() * 60 + now.getMinute();
        if (!day.equals(now.toLocalDate()) || minute < OPEN) {
            return new LiveSession(day, CLOSE, "休市", false);
        }
        if (minute >= CLOSE) {
            return new LiveSession(day, CLOSE, "已收盘", false);
        }
        if (minute >= BREAK && minute <= RESUME) {
            return new LiveSession(day, BREAK, minute == RESUME ? "午后开盘" : "午休", false);
        }
        return new LiveSession(day, minute, "交易中", true);
    }
}
