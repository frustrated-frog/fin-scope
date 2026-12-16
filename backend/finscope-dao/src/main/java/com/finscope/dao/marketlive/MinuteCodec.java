package com.finscope.dao.marketlive;

import com.finscope.domain.marketlive.MinuteLine;
import com.finscope.domain.marketlive.MinuteSample;

import java.io.ByteArrayInputStream;
import java.io.ByteArrayOutputStream;
import java.io.DataInputStream;
import java.io.DataOutputStream;
import java.io.IOException;
import java.io.UncheckedIOException;
import java.util.HashMap;
import java.util.Map;
import java.util.zip.DeflaterOutputStream;
import java.util.zip.InflaterInputStream;

/** Lossless, versioned day block. Times are implicit, no duplicated labels or derived indicators. */
final class MinuteCodec {
    private static final int VERSION = 1;

    private MinuteCodec() {}

    static byte[] encode(Map<String, MinuteLine> lines) {
        var bytes = new ByteArrayOutputStream();
        try (var out = new DataOutputStream(new DeflaterOutputStream(bytes))) {
            out.writeByte(VERSION);
            out.writeInt(lines.size());
            for (var line : lines.values()) {
                var sample = MinuteSample.from(line);
                out.writeUTF(line.code());
                out.writeDouble(sample.previous());
                for (double price : sample.prices()) {
                    out.writeDouble(price);
                }
                for (double amount : sample.amounts()) {
                    out.writeDouble(amount);
                }
            }
        } catch (IOException error) {
            throw new UncheckedIOException(error);
        }
        return bytes.toByteArray();
    }

    static Map<String, MinuteSample> decode(byte[] bytes) {
        var result = new HashMap<String, MinuteSample>();
        try (var in = new DataInputStream(new InflaterInputStream(new ByteArrayInputStream(bytes)))) {
            if (in.readUnsignedByte() != VERSION) {
                throw new IOException("Unsupported pulse day version");
            }
            int size = in.readInt();
            for (int i = 0; i < size; i++) {
                result.put(in.readUTF(), new MinuteSample(in.readDouble(), values(in), values(in)));
            }
            if (in.read() != -1 || result.size() != size) {
                throw new IOException("Invalid pulse day");
            }
        } catch (IOException error) {
            throw new UncheckedIOException(error);
        }
        return result;
    }

    private static double[] values(DataInputStream in) throws IOException {
        var values = new double[MinuteSample.SLOTS];
        for (int i = 0; i < values.length; i++) {
            values[i] = in.readDouble();
        }
        return values;
    }
}
