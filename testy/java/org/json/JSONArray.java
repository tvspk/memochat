package org.json;

import java.util.ArrayList;
import java.util.List;

/** Test stand-in for Android's org.json.JSONArray (see JSONObject.java). */
public class JSONArray {
    final List<Object> list = new ArrayList<>();

    public JSONArray() {}
    public JSONArray(String s) {
        JSONObject.Parser p = new JSONObject.Parser(s);
        Object v = p.value(); p.end();
        if (!(v instanceof JSONArray)) throw new JSONException("not an array");
        list.addAll(((JSONArray) v).list);
    }
    public int length() { return list.size(); }
    public JSONArray put(Object v) { list.add(v == null ? JSONObject.NULL : v); return this; }
    public Object opt(int i) { return i >= 0 && i < list.size() ? list.get(i) : null; }
    public JSONObject optJSONObject(int i) { Object v = opt(i); return v instanceof JSONObject ? (JSONObject) v : null; }
    public String optString(int i) { Object v = opt(i); return v == null ? "" : String.valueOf(v); }
    @Override public String toString() {
        StringBuilder b = new StringBuilder("[");
        for (int i = 0; i < list.size(); i++) { if (i > 0) b.append(','); b.append(JSONObject.write(list.get(i))); }
        return b.append(']').toString();
    }
}
