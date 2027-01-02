"""Static UI evidence only. Keep class linkage, display-list paths and frame labels distinct."""

import collections
import re


class Symbol(str):
    """An addressable name, not a literal event string."""


class FunctionRef:
    def __init__(self, path):
        self.path = path


def literal(v):
    return v if type(v) is str and re.fullmatch(r"[A-Za-z_$][A-Za-z_.$:0-9/-]{0,159}", v) else None


PANELS = {
    "enhancement": r"enhanc|reinforc",
    "disassembly": r"disassembl|dismantl",
    "crafting": r"craft|itemmake|makeitem|blacksmith",
    "shop_rebuy": r"itemshop|(?<!cash)shopprotocol|shopbuy|buyback|rebuy|repurchase|sellitem|(?<!cash)shopmanager",
    "mail": r"mailbox|mailprotocol|mailrequest|mail[_a-z]*(?:attach|list|receiv|delete)|(?:request|open|take)mail",
    "cash_shop": r"cashshop|cashitem|cashinventory|chargeitem|mileage(shop|item)|shoppingcart",
    "avatar_dye": r"avatar.*(?:dye|color)|(?:dye|color).*avatar|dyepopup|dyeprotocol",
    "skills": r"skill(?:popup|protocol|learn|reset|tree|point)|(?:learn|reset|unlearn)skill",
    "stage_and_tower": r"stagemap|stagemission|stage(?:select|entry|enter|protocol)|chaostower|tower(?:rank|entr|popup)",
}


def classify(*names):
    s = " ".join(x for x in names if isinstance(x, str))
    return sorted(k for k, p in PANELS.items() if re.search(p, s, re.I))


class Graph:
    def __init__(self):
        self.exports = {}
        self.labels = {}
        self.bindings = {}
        self.placements = collections.defaultdict(list)
        self.calls = []
        self.members = []
        self.unknown = collections.Counter()

    def classify_call(self, owner, method, argc, av, fscommand):
        edge = None
        event = None
        payload = None
        component = None
        if fscommand:
            edge = fscommand
            event = method
            payload = argc
            return edge, event, payload, component
        if not method:
            return None
        if owner and owner.split(".")[-1] == "ExternalInterface" and method in ("call", "addCallback"):
            edge = "host.outbound" if method == "call" else "host.callback_registration"
            event = literal(av[0]) if av else None
            if method == "call" and argc is not None and argc >= 1:
                payload = argc - 1
            if method == "addCallback" and len(av) >= 2 and isinstance(av[1], Symbol):
                component = str(av[1])
            return edge, event, payload, component
        if owner and owner.endswith("ExternalInterface.call") and method == "apply":
            edge = "host.outbound_apply"
            if len(av) > 1 and isinstance(av[1], tuple) and av[1]:
                event = literal(av[1][0])
                payload = len(av[1]) - 1
            return edge, event, payload, component
        if owner in ("utils.ProtocolUtil", "_global.utils.ProtocolUtil") and method in (
            "requestProtocol",
            "callExternalInterface",
        ):
            edge = "host.wrapper." + method
            if method == "requestProtocol":
                event = literal(av[0]) if av else None
            else:
                # The actual argument vector passed to AS2 Function.apply; do not infer
                # an event from a free string or from an arbitrary array in the scope.
                if len(av) >= 2 and isinstance(av[1], tuple) and av[1]:
                    event = literal(av[1][0])
                    payload = len(av[1]) - 1
            return edge, event, payload, component
        if (
            owner
            and owner.startswith("external.")
            and owner.endswith(".getInstance()")
            and method not in ("getInstance", "toString")
        ):
            edge = "ui.protocol_method"
            event = method
            return edge, event, payload, component
        if owner and method in ("DispatchEvent", "AddListener", "addEventListener", "dispatchEvent"):
            edge = "ui.listener" if method in ("AddListener", "addEventListener") else "ui.dispatch"
            if av and isinstance(av[0], str):
                event = str(av[0])
            component = owner
            return edge, event, payload, component
        return None

    def call(self, scope, frame, offset, obj, name, argc, av, fscommand=None):
        owner = str(obj) if isinstance(obj, Symbol) else None
        method = literal(name)
        classified = self.classify_call(owner, method, argc, av, fscommand)
        if classified is None:
            return
        edge, event, payload, component = classified
        if len(self.calls) >= 120000:
            raise ValueError("UI edge budget exceeded")
        self.calls.append((scope, frame, offset, edge, event, argc, payload, component, owner, method))

    def construct_sites(self, frame_info):
        sites = []
        wrapper_sites = []
        wanted = collections.defaultdict(set)
        for scope, fr, _at, kind, event, _arity, _payload, clip, owner, method in self.calls:
            if kind != "ui.protocol_method":
                continue
            _, linkage, _ = frame_info(scope, fr)
            caller = classify(linkage, event, owner, self.bindings.get(scope), clip)
            if caller and owner:
                wanted["__Packages." + owner.removesuffix(".getInstance()"), method].update(caller)
        counts = collections.Counter()
        panels = {name: collections.Counter() for name in PANELS}
        for scope, frame, at, edge, event, argc, payload, component, owner, method in self.calls:
            sid, linkage, label = frame_info(scope, frame)
            binding = self.bindings.get(scope)
            categories = classify(linkage, event, owner, binding, component)
            if (
                linkage == "__Packages.utils.ProtocolUtil"
                and binding in ("requestProtocol", "callExternalInterface")
                and edge.startswith("host.")
            ):
                wrapper_sites.append(
                    {
                        "id": hex(at),
                        "method": binding,
                        "callee": (owner or "") + "." + (method or ""),
                        "kind": edge,
                    }
                )
            if edge.startswith("host."):
                categories = sorted(set(categories) | wanted.get((linkage, binding), set()))
            if not categories:
                continue
            if edge.startswith("ui.") and not linkage:
                continue
            rec = {
                "id": hex(at),
                "panels": categories,
                "kind": edge,
                "symbol": event,
                "receiver": owner,
                "avm_argc": argc,
                "host_payload_argc": payload,
                "exported_component": linkage,
                "function": binding,
                "component_receiver": component,
                "frame": frame,
                "frame_label": label,
                "scope": scope,
            }
            if sid in self.placements:
                rec["placed_instances"] = self.placements[sid]
            sites.append(rec)
            counts[edge] += 1
            for n in categories:
                panels[n][edge] += 1
        return sites, wrapper_sites, counts, panels

    def output(self):
        def frame_info(scope, frame):
            m = re.search(r"/init:(\d+)@", scope)
            sid = int(m.group(1)) if m else None
            origin = scope.split("/")[0]
            if sid is None and origin.startswith("sprite:"):
                sid = int(origin.split(":")[1])
            # The enclosing tag's frame, not a guessed target display frame.
            return sid, self.exports.get(sid), self.labels.get((origin, frame))

        sites, wrapper_sites, counts, panels = self.construct_sites(frame_info)
        definitions = collections.defaultdict(list)
        for s in sites:
            if s["kind"].startswith("host."):
                definitions[s["exported_component"], s["function"]].append(s["id"])
        links = []
        for s in sites:
            if s["kind"] != "ui.protocol_method" or not s["receiver"]:
                continue
            target = "__Packages." + s["receiver"].removesuffix(".getInstance()")
            for site in definitions.get((target, s["symbol"]), ()):
                links.append({"ui_site": s["id"], "implementation_site": site})
        return {
            "schema": 1,
            "ui_to_protocol_sites": links,
            "host_wrapper_definitions": wrapper_sites,
            "scope": "Static local call sites, not proof a user action reached native code.",
            "unknown_values": "null means missing evidence, not zero; AVM arity is not callback or packet arity.",
            "exports": len(self.exports),
            "frame_labels": len(self.labels),
            "placed_symbol_ids": len(self.placements),
            "panel_counts": panels,
            "by_kind": dict(counts),
            "sites": sites,
        }


def compact(graph):
    """A deterministic lossless column representation for committing symbol metadata."""
    symbol_fields = (
        "kind",
        "symbol",
        "receiver",
        "exported_component",
        "function",
        "component_receiver",
        "frame_label",
        "scope",
    )
    names = sorted({r[f] for r in graph["sites"] for f in symbol_fields if r[f] is not None})
    ix = {k: i for i, k in enumerate(names)}
    panels = list(PANELS)
    data = []
    for r in graph["sites"]:
        data.append(
            [
                r["id"],
                sum(1 << panels.index(p) for p in r["panels"]),
                r["avm_argc"],
                r["host_payload_argc"],
                r["frame"],
                *[ix.get(r[k]) for k in symbol_fields],
                r.get("placed_instances"),
            ]
        )
    return {
        **{k: v for k, v in graph.items() if k != "sites"},
        "encoding": "column-v1",
        "panels_by_bit": panels,
        "columns": [
            "id",
            "panel_bitset",
            "avm_argc",
            "host_payload_argc",
            "frame",
            *symbol_fields,
            "placed_instances",
        ],
        "symbol_index_columns": list(symbol_fields),
        "symbols": names,
        "sites": data,
    }
