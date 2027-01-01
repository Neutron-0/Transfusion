mod record;
mod stats;
mod store;

use std::env;
use std::process;

fn run() -> i32 {
    let args: Vec<String> = env::args().skip(1).collect();
    if args.len() < 2 {
        eprintln!("usage: rec_store <add|get|list|remove|stats> <file> [args...]");
        return 2;
    }
    let cmd = args[0].as_str();
    let path = args[1].as_str();

    if cmd == "add" {
        if args.len() != 5 {
            eprintln!("usage: rec_store add <file> <id> <name> <score>");
            return 2;
        }
        let score: i64 = match args[4].parse() {
            Ok(v) => v,
            Err(_) => {
                eprintln!("invalid score: {}", args[4]);
                return 2;
            }
        };
        let mut records = match store::load_records(path) {
            Ok(r) => r,
            Err(_) => Vec::new(),
        };
        let rec = record::Record {
            id: args[2].clone(),
            name: args[3].clone(),
            score,
        };
        let added = store::upsert_record(&mut records, rec);
        if let Err(msg) = store::save_records(path, &records) {
            eprintln!("{}", msg);
            return 2;
        }
        if added {
            println!("added {}", args[2]);
        } else {
            println!("updated {}", args[2]);
        }
        0
    } else if cmd == "list" {
        let records = match store::load_records(path) {
            Ok(r) => r,
            Err(msg) => {
                eprintln!("{}", msg);
                return 2;
            }
        };
        for r in &records {
            println!("{}", record::format_record(r));
        }
        0
    } else if cmd == "get" {
        if args.len() != 3 {
            eprintln!("usage: rec_store get <file> <id>");
            return 2;
        }
        let records = match store::load_records(path) {
            Ok(r) => r,
            Err(msg) => {
                eprintln!("{}", msg);
                return 2;
            }
        };
        if let Some(idx) = store::find_index(&records, &args[2]) {
            println!("{}", record::format_record(&records[idx]));
            0
        } else {
            eprintln!("not found: {}", args[2]);
            1
        }
    } else if cmd == "remove" {
        if args.len() != 3 {
            eprintln!("usage: rec_store remove <file> <id>");
            return 2;
        }
        let mut records = match store::load_records(path) {
            Ok(r) => r,
            Err(msg) => {
                eprintln!("{}", msg);
                return 2;
            }
        };
        if !store::remove_record(&mut records, &args[2]) {
            eprintln!("not found: {}", args[2]);
            return 1;
        }
        if let Err(msg) = store::save_records(path, &records) {
            eprintln!("{}", msg);
            return 2;
        }
        println!("removed {}", args[2]);
        0
    } else if cmd == "stats" {
        let records = match store::load_records(path) {
            Ok(r) => r,
            Err(msg) => {
                eprintln!("{}", msg);
                return 2;
            }
        };
        let s = stats::compute_stats(&records);
        println!("{}", stats::format_stats(&s));
        0
    } else {
        eprintln!("unknown command: {}", cmd);
        2
    }
}

fn main() {
    process::exit(run());
}
