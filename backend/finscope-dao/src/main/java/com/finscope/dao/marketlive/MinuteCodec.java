package com.finscope.dao.marketlive;

import com.finscope.domain.marketlive.MinuteLine;
import com.finscope.domain.marketlive.MinuteSample;

import java.io.BufferedInputStream;
import java.io.BufferedOutputStream;
import java.io.ByteArrayInputStream;
import java.io.ByteArrayOutputStream;
import java.io.DataInputStream;
import java.io.DataOutputStream;
import java.io.IOException;
import java.io.UncheckedIOException;
import java.nio.ByteBuffer;
import java.util.HashMap;
import java.util.Map;
import java.util.zip.DeflaterOutputStream;
import java.util.zip.InflaterInputStream;

/** Lossless, versioned day block. Times are implicit, no duplicated labels or derived indicators. */
final class MinuteCodec {
    private static final int VERSION = 1;
    private static final int ROW_BYTES = (1 + 2 * MinuteSample.SLOTS) * Double.BYTES;

    private MinuteCodec() {}

    static byte[] encode(Map<String, MinuteLine> lines) {
        var bytes = new ByteArrayOutputStream();
        try (var out = new DataOutputStream(new BufferedOutputStream(new DeflaterOutputStream(bytes)))) {
            out.writeByte(VERSION);
            out.writeInt(lines.size());
            byte[] row = new byte[ROW_BYTES];
            var values = ByteBuffer.wrap(row).asDoubleBuffer();
            for (var line : lines.values()) {
                var sample = MinuteSample.from(line);
                out.writeUTF(line.code());
                values.clear().put(sample.previous()).put(sample.prices()).put(sample.amounts());
                out.write(row);
            }
        } catch (IOException error) {
            throw new UncheckedIOException(error);
        }
        return bytes.toByteArray();
    }

    static Map<String, MinuteSample> decode(byte[] bytes) {
        var result = new HashMap<String, MinuteSample>();
        var stream = new InflaterInputStream(new ByteArrayInputStream(bytes));
        try (var in = new DataInputStream(new BufferedInputStream(stream))) {
            if (in.readUnsignedByte() != VERSION) {
                throw new IOException("Unsupported pulse day version");
            }
            int size = in.readInt();
            byte[] row = new byte[ROW_BYTES];
            var values = ByteBuffer.wrap(row).asDoubleBuffer();
            for (int i = 0; i < size; i++) {
                String code = in.readUTF();
                in.readFully(row);
                var prices = new double[MinuteSample.SLOTS];
                var amounts = new double[MinuteSample.SLOTS];
                double previous = values.rewind().get();
                values.get(prices).get(amounts);
                result.put(code, new MinuteSample(previous, prices, amounts));
            }
            if (in.read() != -1 || result.size() != size) {
                throw new IOException("Invalid pulse day");
            }
        } catch (IOException error) {
            throw new UncheckedIOException(error);
        }
        return result;
    }
}
