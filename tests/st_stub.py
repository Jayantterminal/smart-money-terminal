"""A tiny fake `streamlit` (and plotly) that records nothing and renders nothing: just enough for app.py to run
top to bottom in a test, so Python errors in the page code (typos, bad column names, wrong types) show up
without a browser. It cannot check how anything LOOKS."""
import sys
import types


class Any_:
    def __init__(self, *a, **k):
        pass

    def __call__(self, *a, **k):
        return Any_()

    def __getattr__(self, n):
        if n.startswith("__"):
            raise AttributeError(n)
        return Any_()

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False

    def __iter__(self):
        return iter([Any_(), Any_(), Any_()])

    def __bool__(self):
        return False


class State(dict):
    __getattr__ = dict.get

    def __setattr__(self, k, v):
        self[k] = v


class Stop(Exception):
    pass


class DfEvent:
    class selection:
        rows = []


def build(force=None, state=None):
    force = force or {}
    st = types.ModuleType("streamlit")
    st.session_state = State(state or {})
    st.calls = {"dataframe": 0, "errors": [], "stock_dialog": []}

    def passthrough_deco(*a, **k):
        if len(a) == 1 and callable(a[0]) and not k:
            return a[0]
        return lambda f: f

    st.cache_data = type("C", (), {"__call__": staticmethod(passthrough_deco), "clear": staticmethod(lambda: None)})()
    st.cache_resource = passthrough_deco
    st.dialog = lambda *a, **k: (lambda f: f)
    st.secrets = {}
    st.context = types.SimpleNamespace(theme=types.SimpleNamespace(type="light"))
    st.column_config = Any_()

    def columns(spec, **k):
        n = spec if isinstance(spec, int) else len(spec)
        return [Any_() for _ in range(n)]
    st.columns = columns
    st.tabs = lambda labels: [Any_() for _ in labels]

    def stop():
        raise Stop()
    st.stop = stop
    st.rerun = stop

    def selectbox(label, options, index=0, key=None, **k):
        if key in force:
            return force[key]
        options = list(options)
        return options[index] if index is not None and options else None
    st.selectbox = selectbox

    def seg(label, options, default=None, key=None, **k):
        return force.get(key, default)
    st.segmented_control = seg
    st.pills = seg
    st.radio = lambda label, options, index=0, **k: list(options)[index or 0]
    st.text_input = lambda *a, **k: ""
    st.number_input = lambda label, min_value=None, max_value=None, value=None, **k: value
    st.checkbox = lambda *a, **k: k.get("value", False)
    st.toggle = st.checkbox
    st.slider = lambda label, min_value=0, max_value=1, value=None, **k: value
    st.button = lambda *a, key=None, **k: bool(force.get(key, False))
    st.download_button = lambda *a, **k: False
    st.file_uploader = lambda *a, key=None, **k: force.get(key)
    st.multiselect = lambda label, options, default=None, **k: list(default or [])
    st.date_input = lambda label, value=None, **k: value
    st.link_button = lambda *a, **k: Any_()

    def dataframe(data, *a, **k):
        st.calls["dataframe"] += 1
        if hasattr(data, "to_html"):
            data.to_html()          # makes sure a Styler really renders
        return DfEvent()
    st.dataframe = dataframe

    def error(msg, *a, **k):
        st.calls["errors"].append(str(msg))
    st.error = error
    for name in ("markdown", "caption", "info", "warning", "success", "write", "subheader", "header", "title",
                 "plotly_chart", "set_page_config", "expander", "container", "empty", "spinner", "popover",
                 "line_chart", "bar_chart", "metric", "html", "code", "divider", "text", "image", "toast",
                 "form", "form_submit_button", "sidebar", "fragment"):
        setattr(st, name, Any_())
    st.fragment = lambda *a, **k: (lambda f: f)
    return st


def install(monkeypatch, **kw):
    st = build(**kw)
    monkeypatch.setitem(sys.modules, "streamlit", st)
    for name in ("plotly", "plotly.graph_objects", "plotly.subplots", "plotly.express"):
        monkeypatch.setitem(sys.modules, name, Any_() if False else types.ModuleType(name))
    go = sys.modules["plotly.graph_objects"]
    go.Figure = Any_
    go.Scatter = Any_
    go.Bar = Any_
    go.Candlestick = Any_
    sys.modules["plotly.subplots"].make_subplots = lambda *a, **k: Any_()
    sys.modules["plotly"].graph_objects = go
    return st
