package org.json;

import java.util.Iterator;
import java.util.LinkedHashMap;
import java.util.Map;

/**
 * Test stand-in for Android's org.json.JSONObject, only for running SyncCore.java on a computer (testy/test_synccore.py).
 * Implements just what SyncCore uses, with Android's behaviour (e.g. optString of a JSON null is "null").
 * The app itself uses the real class from the Android platform.
 */
public class JSONObject {
    public static final Object NULL = new Object() {
        @Override public String toString() { return "null"; }
        @Override public boolean equals(Object o) { return o == this || o == null; }
        @Override public int hashCode() { return 0; }
    };
    final Map<String, Object> map = new LinkedHashMap<>();

    public JSONObject() {}
    public JSONObject(String s) {
        Parser p = new Parser(s);
        Object v = p.value(); p.end();
        if (!(v instanceof JSONObject)) throw new JSONException("not an object");
        map.putAll(((JSONObject) v).map);
    }

    public JSONObject put(String k, Object v) {
        if (k == null) throw new JSONException("null key");
        if (v == null) map.remove(k); else map.put(k, v);
        return this;
    }
    public JSONObject put(String k, long v) { return put(k, (Object) v); }
    public JSONObject put(String k, boolean v) { return put(k, (Object) v); }
    public Object opt(String k) { return k == null ? null : map.get(k); }
    public Iterator<String> keys() { return map.keySet().iterator(); }
    public int length() { return map.size(); }

    public String optString(String k) { return optString(k, ""); }
    public String optString(String k, String def) { Object v = opt(k); return v == null ? def : String.valueOf(v); }
    public long optLong(String k) { return optLong(k, 0); }
    public long optLong(String k, long def) {
        Object v = opt(k);
        if (v instanceof Number) return ((Number) v).longValue();
        if (v instanceof String) try { return (long) Double.parseDouble((String) v); } catch (NumberFormatException e) { return def; }
        return def;
    }
    public boolean optBoolean(String k) { return optBoolean(k, false); }
    public boolean optBoolean(String k, boolean def) {
        Object v = opt(k);
        if (v instanceof Boolean) return (Boolean) v;
        if ("true".equalsIgnoreCase(String.valueOf(v))) return true;
        if ("false".equalsIgnoreCase(String.valueOf(v))) return false;
        return def;
    }
    public JSONObject optJSONObject(String k) { Object v = opt(k); return v instanceof JSONObject ? (JSONObject) v : null; }
    public JSONArray optJSONArray(String k) { Object v = opt(k); return v instanceof JSONArray ? (JSONArray) v : null; }

    @Override public String toString() {
        StringBuilder b = new StringBuilder("{");
        boolean first = true;
        for (Map.Entry<String, Object> e : map.entrySet()) {
            if (!first) b.append(','); first = false;
            b.append(quote(e.getKey())).append(':').append(write(e.getValue()));
        }
        return b.append('}').toString();
    }

    static String write(Object v) {
        if (v == null || v == NULL) return "null";
        if (v instanceof String) return quote((String) v);
        if (v instanceof Double && ((Double) v) == Math.rint((Double) v) && !((Double) v).isInfinite()) return String.valueOf(((Double) v).longValue());
        return v.toString();
    }
    static String quote(String s) {
        StringBuilder b = new StringBuilder("\"");
        for (char c : s.toCharArray()) {
            switch (c) {
                case '"': b.append("\\\""); break;
                case '\\': b.append("\\\\"); break;
                case '\n': b.append("\\n"); break;
                case '\r': b.append("\\r"); break;
                case '\t': b.append("\\t"); break;
                default: if (c < 0x20) b.append(String.format("\\u%04x", (int) c)); else b.append(c);
            }
        }
        return b.append('"').toString();
    }

    /** small JSON parser: numbers become Integer, Long or Double like in org.json */
    static final class Parser {
        final String s; int i = 0;
        Parser(String s) { this.s = s; }
        void ws() { while (i < s.length() && Character.isWhitespace(s.charAt(i))) i++; }
        void end() { ws(); if (i != s.length()) throw new JSONException("trailing data at " + i); }
        char next() { if (i >= s.length()) throw new JSONException("end of input"); return s.charAt(i++); }
        Object value() {
            ws(); char c = next();
            if (c == '{') {
                JSONObject o = new JSONObject(); ws();
                if (s.charAt(i) == '}') { i++; return o; }
                while (true) {
                    ws(); if (next() != '"') throw new JSONException("key expected at " + (i - 1));
                    String k = str(); ws(); if (next() != ':') throw new JSONException("':' expected");
                    Object v = value(); o.map.put(k, v); ws();
                    char d = next(); if (d == '}') return o; if (d != ',') throw new JSONException("',' expected");
                }
            }
            if (c == '[') {
                JSONArray a = new JSONArray(); ws();
                if (s.charAt(i) == ']') { i++; return a; }
                while (true) {
                    a.list.add(value()); ws();
                    char d = next(); if (d == ']') return a; if (d != ',') throw new JSONException("',' expected");
                }
            }
            if (c == '"') return str();
            if (s.startsWith("true", i - 1)) { i += 3; return Boolean.TRUE; }
            if (s.startsWith("false", i - 1)) { i += 4; return Boolean.FALSE; }
            if (s.startsWith("null", i - 1)) { i += 3; return NULL; }
            int st = i - 1;
            while (i < s.length() && "+-0123456789.eE".indexOf(s.charAt(i)) >= 0) i++;
            String n = s.substring(st, i);
            try {
                if (n.matches("-?\\d+")) { long l = Long.parseLong(n); return l == (int) l ? (Object) (int) l : (Object) l; }
                return Double.parseDouble(n);
            } catch (NumberFormatException e) { throw new JSONException("bad value at " + st); }
        }
        String str() {
            StringBuilder b = new StringBuilder();
            while (true) {
                char c = next();
                if (c == '"') return b.toString();
                if (c != '\\') { b.append(c); continue; }
                char e = next();
                switch (e) {
                    case 'n': b.append('\n'); break; case 't': b.append('\t'); break; case 'r': b.append('\r'); break;
                    case 'b': b.append('\b'); break; case 'f': b.append('\f'); break;
                    case 'u': b.append((char) Integer.parseInt(s.substring(i, i + 4), 16)); i += 4; break;
                    default: b.append(e);
                }
            }
        }
    }
}
