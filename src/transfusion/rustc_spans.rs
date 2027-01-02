#![feature(rustc_private)]
extern crate rustc_attr_ir;
extern crate rustc_driver;
extern crate rustc_hir;
extern crate rustc_interface;
extern crate rustc_middle;
extern crate rustc_span;

use rustc_attr_ir as attr_ir;
use rustc_hir as hir;
use rustc_hir::def::{DefKind, Res};
use rustc_hir::intravisit::{self, Visitor};
use rustc_middle::ty::{TyCtxt, TypeckResults};
use rustc_span::def_id::DefId;
use rustc_span::source_map::SourceMap;
use rustc_span::symbol::sym;
use rustc_span::Span;
use std::collections::{BTreeSet, HashMap};
use std::env;

fn esc(s: &str) -> String {
    let mut out = String::with_capacity(s.len() + 2);
    out.push('"');
    for ch in s.chars() {
        match ch {
            '"' => out.push_str("\\\""),
            '\\' => out.push_str("\\\\"),
            '\n' => out.push_str("\\n"),
            '\r' => out.push_str("\\r"),
            '\t' => out.push_str("\\t"),
            c if (c as u32) < 0x20 => {
                out.push_str(&format!("\\u{:04x}", c as u32));
            }
            c => out.push(c),
        }
    }
    out.push('"');
    out
}

fn def_id_str<'tcx>(tcx: TyCtxt<'tcx>, def_id: DefId) -> String {
    let krate = tcx.crate_name(def_id.krate);
    format!("{}:{}", krate, def_id.index.as_u32())
}

fn full_def_path<'tcx>(tcx: TyCtxt<'tcx>, def_id: DefId) -> String {
    let krate = tcx.crate_name(def_id.krate);
    let k = krate.as_str();
    let raw = tcx.def_path_str(def_id);
    if def_id.is_local() {
        if raw.is_empty() {
            k.to_string()
        } else if raw == k || raw.starts_with(&format!("{}::", k)) {
            raw
        } else {
            format!("{}::{}", k, raw)
        }
    } else {
        raw
    }
}

fn module_path_of<'tcx>(tcx: TyCtxt<'tcx>, def_id: DefId) -> String {
    let mut parts: Vec<String> = Vec::new();
    let mut cur = def_id;
    while let Some(parent) = tcx.opt_parent(cur) {
        let pk = tcx.def_kind(parent);
        if matches!(pk, DefKind::Mod) {
            if parent.is_crate_root() {
                break;
            }
            parts.push(tcx.item_name(parent).to_string());
        }
        cur = parent;
    }
    parts.reverse();
    parts.join("::")
}

/// Maps rustc SourceMap normalized byte offsets (CRLF -> LF) back to raw on-disk byte offsets.
struct FileOffsetMapper {
    cache: HashMap<String, Option<Vec<usize>>>,
}

impl FileOffsetMapper {
    fn new() -> Self {
        Self {
            cache: HashMap::new(),
        }
    }

    fn map_offset(&mut self, fname: &str, norm_off: usize) -> usize {
        let table = self.cache.entry(fname.to_string()).or_insert_with(|| {
            let raw = std::fs::read(fname).ok()?;
            if !raw.contains(&b'\r') {
                return None; // Fast path: no CRLF normalization occurred.
            }
            let mut map = Vec::with_capacity(raw.len() + 1);
            let mut i = 0;
            while i < raw.len() {
                map.push(i);
                if raw[i] == b'\r' && i + 1 < raw.len() && raw[i + 1] == b'\n' {
                    // rustc collapses "\r\n" into "\n" (1 byte in SourceMap).
                    i += 2;
                } else {
                    i += 1;
                }
            }
            map.push(raw.len());
            Some(map)
        });
        match table {
            Some(map) => {
                if norm_off < map.len() {
                    map[norm_off]
                } else {
                    *map.last().unwrap_or(&norm_off)
                }
            }
            None => norm_off,
        }
    }
}

fn span_file_bytes(
    sm: &SourceMap,
    mapper: &mut FileOffsetMapper,
    span: Span,
) -> Option<(String, usize, usize)> {
    let span = span.source_callsite();
    if span.is_dummy() {
        return None;
    }
    let lo_file = sm.lookup_source_file(span.lo());
    let hi_file = sm.lookup_source_file(span.hi());
    if lo_file.start_pos != hi_file.start_pos {
        return None;
    }
    let norm_start = (span.lo() - lo_file.start_pos).0 as usize;
    let norm_end = (span.hi() - lo_file.start_pos).0 as usize;
    if norm_start > norm_end {
        return None;
    }
    let fname = lo_file.name.prefer_remapped_unconditionally().to_string();
    let start = mapper.map_offset(&fname, norm_start);
    let end = mapper.map_offset(&fname, norm_end);
    Some((fname, start, end))
}

fn cfg_entry_has_test(entry: &attr_ir::CfgEntry) -> bool {
    match entry {
        attr_ir::CfgEntry::NameValue { name, .. } => *name == sym::test,
        attr_ir::CfgEntry::All(xs, _) | attr_ir::CfgEntry::Any(xs, _) => {
            xs.iter().any(cfg_entry_has_test)
        }
        attr_ir::CfgEntry::Not(inner, _) => cfg_entry_has_test(inner),
        _ => false,
    }
}

fn is_test_attr_or_cfg<'tcx>(tcx: TyCtxt<'tcx>, def_id: DefId) -> bool {
    if attr_ir::find_attr!(tcx, def_id, RustcTestMarker(_)) {
        return true;
    }
    #[allow(deprecated)]
    for attr in tcx.get_all_attrs(def_id) {
        if let attr_ir::Attribute::Parsed(attr_ir::AttributeKind::CfgTrace(entries)) = attr {
            for (entry, _) in entries {
                if cfg_entry_has_test(entry) {
                    return true;
                }
            }
        }
    }
    false
}

fn is_in_test_context<'tcx>(tcx: TyCtxt<'tcx>, def_id: DefId) -> bool {
    let mut cur = Some(def_id);
    while let Some(did) = cur {
        if is_test_attr_or_cfg(tcx, did) {
            return true;
        }
        cur = tcx.opt_parent(did);
    }
    false
}

struct CalleeCollector<'a, 'tcx> {
    tcx: TyCtxt<'tcx>,
    typeck: &'a TypeckResults<'tcx>,
    seen: BTreeSet<(String, String, bool)>,
}

impl<'a, 'tcx> CalleeCollector<'a, 'tcx> {
    fn record(&mut self, did: DefId) {
        let kind = self.tcx.def_kind(did);
        if matches!(
            kind,
            DefKind::Fn | DefKind::AssocFn | DefKind::Struct | DefKind::Enum | DefKind::Ctor(..)
        ) {
            let id = def_id_str(self.tcx, did);
            let path = full_def_path(self.tcx, did);
            let is_local = did.is_local();
            self.seen.insert((id, path, is_local));
        }
    }
}

impl<'a, 'tcx> Visitor<'tcx> for CalleeCollector<'a, 'tcx> {
    fn visit_expr(&mut self, expr: &'tcx hir::Expr<'tcx>) {
        match &expr.kind {
            hir::ExprKind::Path(qpath) => {
                let res = self.typeck.qpath_res(qpath, expr.hir_id);
                if let Res::Def(_, did) = res {
                    self.record(did);
                }
            }
            hir::ExprKind::MethodCall(..) => {
                if let Some(did) = self.typeck.type_dependent_def_id(expr.hir_id) {
                    self.record(did);
                }
            }
            hir::ExprKind::Struct(qpath, ..) => {
                let res = self.typeck.qpath_res(qpath, expr.hir_id);
                if let Res::Def(_, did) = res {
                    self.record(did);
                }
            }
            _ => {}
        }
        intravisit::walk_expr(self, expr);
    }
}

fn collect_callees<'tcx>(tcx: TyCtxt<'tcx>, def_id: hir::def_id::LocalDefId, body: &'tcx hir::Body<'tcx>) -> String {
    let typeck = tcx.typeck(def_id);
    let mut collector = CalleeCollector {
        tcx,
        typeck,
        seen: BTreeSet::new(),
    };
    collector.visit_expr(body.value);
    let parts: Vec<String> = collector
        .seen
        .into_iter()
        .map(|(id, path, is_local)| {
            format!(
                "{{\"def_id\":{},\"def_path\":{},\"local\":{}}}",
                esc(&id),
                esc(&path),
                is_local
            )
        })
        .collect();
    format!("[{}]", parts.join(","))
}

fn opt_usize_json(v: Option<usize>) -> String {
    match v {
        Some(n) => n.to_string(),
        None => "null".to_string(),
    }
}

struct ExtractSpans;

impl rustc_driver::Callbacks for ExtractSpans {
    fn after_analysis<'tcx>(
        &mut self,
        _compiler: &rustc_interface::interface::Compiler,
        tcx: TyCtxt<'tcx>,
    ) -> rustc_driver::Compilation {
        let sm = tcx.sess.source_map();
        let mut mapper = FileOffsetMapper::new();
        let crate_name = tcx.crate_name(rustc_span::def_id::LOCAL_CRATE).to_string();
        let mut records: Vec<String> = Vec::new();

        for item_id in tcx.hir_crate_items(()).free_items() {
            let item = tcx.hir_item(item_id);
            let def_id = item_id.owner_id.def_id;
            let did_global = def_id.to_def_id();
            let did_s = def_id_str(tcx, did_global);
            let dpath = full_def_path(tcx, did_global);
            let mpath = module_path_of(tcx, did_global);
            let is_test = is_in_test_context(tcx, did_global);

            match &item.kind {
                hir::ItemKind::Fn { body: body_id, .. } => {
                    let Some((file, byte_start, byte_end)) = span_file_bytes(sm, &mut mapper, item.span) else {
                        continue;
                    };
                    let body = tcx.hir_body(*body_id);
                    let (body_start, body_end) = match span_file_bytes(sm, &mut mapper, body.value.span) {
                        Some((_, bs, be)) => (Some(bs), Some(be)),
                        None => (None, None),
                    };
                    let callees_json = collect_callees(tcx, def_id, body);
                    records.push(format!(
                        "{{\"def_id\":{},\"def_path\":{},\"crate\":{},\"module_path\":{},\"kind\":\"fn\",\"file\":{},\"byte_start\":{},\"byte_end\":{},\"body_byte_start\":{},\"body_byte_end\":{},\"is_test\":{},\"callees\":{}}}",
                        esc(&did_s),
                        esc(&dpath),
                        esc(&crate_name),
                        esc(&mpath),
                        esc(&file),
                        byte_start,
                        byte_end,
                        opt_usize_json(body_start),
                        opt_usize_json(body_end),
                        is_test,
                        callees_json
                    ));
                }
                hir::ItemKind::Struct(..) => {
                    let Some((file, byte_start, byte_end)) = span_file_bytes(sm, &mut mapper, item.span) else {
                        continue;
                    };
                    records.push(format!(
                        "{{\"def_id\":{},\"def_path\":{},\"crate\":{},\"module_path\":{},\"kind\":\"struct\",\"file\":{},\"byte_start\":{},\"byte_end\":{},\"body_byte_start\":null,\"body_byte_end\":null,\"is_test\":{},\"callees\":[]}}",
                        esc(&did_s),
                        esc(&dpath),
                        esc(&crate_name),
                        esc(&mpath),
                        esc(&file),
                        byte_start,
                        byte_end,
                        is_test
                    ));
                }
                hir::ItemKind::Enum(..) => {
                    let Some((file, byte_start, byte_end)) = span_file_bytes(sm, &mut mapper, item.span) else {
                        continue;
                    };
                    records.push(format!(
                        "{{\"def_id\":{},\"def_path\":{},\"crate\":{},\"module_path\":{},\"kind\":\"enum\",\"file\":{},\"byte_start\":{},\"byte_end\":{},\"body_byte_start\":null,\"body_byte_end\":null,\"is_test\":{},\"callees\":[]}}",
                        esc(&did_s),
                        esc(&dpath),
                        esc(&crate_name),
                        esc(&mpath),
                        esc(&file),
                        byte_start,
                        byte_end,
                        is_test
                    ));
                }
                hir::ItemKind::Mod(..) => {
                    let Some((file, byte_start, byte_end)) = span_file_bytes(sm, &mut mapper, item.span) else {
                        continue;
                    };
                    records.push(format!(
                        "{{\"def_id\":{},\"def_path\":{},\"crate\":{},\"module_path\":{},\"kind\":\"mod\",\"file\":{},\"byte_start\":{},\"byte_end\":{},\"body_byte_start\":null,\"body_byte_end\":null,\"is_test\":{},\"callees\":[]}}",
                        esc(&did_s),
                        esc(&dpath),
                        esc(&crate_name),
                        esc(&mpath),
                        esc(&file),
                        byte_start,
                        byte_end,
                        is_test
                    ));
                }
                hir::ItemKind::Impl(imp) => {
                    for item_ref in imp.items {
                        let m_def = item_ref.owner_id.def_id;
                        if !matches!(tcx.def_kind(m_def), DefKind::AssocFn) {
                            continue;
                        }
                        let impl_item = tcx.hir_impl_item(*item_ref);
                        let m_global = m_def.to_def_id();
                        let m_did_s = def_id_str(tcx, m_global);
                        let m_dpath = full_def_path(tcx, m_global);
                        let m_mpath = module_path_of(tcx, m_global);
                        let m_is_test = is_in_test_context(tcx, m_global);
                        let Some((file, byte_start, byte_end)) = span_file_bytes(sm, &mut mapper, impl_item.span) else {
                            continue;
                        };
                        let (body_start, body_end, callees_json) = if let hir::ImplItemKind::Fn(_, body_id) = impl_item.kind {
                            let body = tcx.hir_body(body_id);
                            let bs_be = match span_file_bytes(sm, &mut mapper, body.value.span) {
                                Some((_, bs, be)) => (Some(bs), Some(be)),
                                None => (None, None),
                            };
                            let cj = collect_callees(tcx, m_def, body);
                            (bs_be.0, bs_be.1, cj)
                        } else {
                            (None, None, "[]".to_string())
                        };
                        records.push(format!(
                            "{{\"def_id\":{},\"def_path\":{},\"crate\":{},\"module_path\":{},\"kind\":\"method\",\"file\":{},\"byte_start\":{},\"byte_end\":{},\"body_byte_start\":{},\"body_byte_end\":{},\"is_test\":{},\"callees\":{}}}",
                            esc(&m_did_s),
                            esc(&m_dpath),
                            esc(&crate_name),
                            esc(&m_mpath),
                            esc(&file),
                            byte_start,
                            byte_end,
                            opt_usize_json(body_start),
                            opt_usize_json(body_end),
                            m_is_test,
                            callees_json
                        ));
                    }
                }
                _ => {}
            }
        }

        let raw_args: Vec<String> = env::args().collect();
        let crate_type = raw_args
            .windows(2)
            .find(|w| w[0] == "--crate-type")
            .map(|w| w[1].clone())
            .unwrap_or_else(|| "lib".to_string());
        let json_out = format!(
            "{{\"crate\":{},\"crate_type\":{},\"items\":[{}]}}",
            esc(&crate_name),
            esc(&crate_type),
            records.join(",")
        );
        if let Ok(out_dir) = env::var("TRANSFUSION_SPANS_OUT_DIR") {
            let out_path = std::path::Path::new(&out_dir)
                .join(format!("{}_{}_{}.json", crate_name, crate_type, std::process::id()));
            let _ = std::fs::write(out_path, json_out);
            rustc_driver::Compilation::Continue
        } else {
            println!("{}", json_out);
            rustc_driver::Compilation::Stop
        }
    }
}

fn main() {
    let args: Vec<String> = env::args().collect();
    rustc_driver::compiler_entrypoint(&args, &mut ExtractSpans);
}
