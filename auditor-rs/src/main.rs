//! clubvote-audit: independent Orchard note decryption for Club Vote auditors.
//!
//! Reads raw Zcash transactions (JSON lines `{"txid","height","hex"}`) on stdin and prints
//! every Orchard output the given viewing key can decrypt:
//!   * "in"  outputs received by the ballot box (registrations, ballots, the results anchor),
//!           decrypted with the incoming viewing key;
//!   * "out" outputs the ballot box sent (credentials, the budget payout), recovered with the
//!           outgoing viewing key, with the recipient address. Needs the full viewing key.
//! A viewing key can read but never spend.
//!
//! Usage:
//!   clubvote-audit uivk <network> <ufvk>                     incoming-only key (no payout audit)
//!   clubvote-audit decrypt <network> <ufvk|uivk> < txs.jsonl
//! network: regtest | test | main

use std::io::{self, BufRead, Write};

use orchard::keys::{OutgoingViewingKey, PreparedIncomingViewingKey, Scope};
use orchard::note_encryption::OrchardDomain;
use zcash_keys::address::UnifiedAddress;
use zcash_keys::keys::{UnifiedFullViewingKey, UnifiedIncomingViewingKey};
use zcash_note_encryption::{try_note_decryption, try_output_recovery_with_ovk};
use zcash_primitives::transaction::Transaction;
use zcash_protocol::consensus::{BlockHeight, BranchId, Network, NetworkUpgrade, Parameters};
use zcash_protocol::local_consensus::LocalNetwork;

fn regtest() -> LocalNetwork {
    // zcashd regtest as started by scripts/regtest_up.sh: every upgrade through NU6.1 at height 1.
    LocalNetwork::new(&[(NetworkUpgrade::Nu6_1, BlockHeight::from_u32(1))]).expect("valid regtest params")
}

fn keys<P: Parameters>(p: &P, key: &str) -> Result<(orchard::keys::IncomingViewingKey, Option<OutgoingViewingKey>), String> {
    if key.starts_with("uivk") {
        let k = UnifiedIncomingViewingKey::decode(p, key).map_err(|e| e.to_string())?;
        let ivk = k.orchard().clone().ok_or("viewing key has no Orchard component")?;
        Ok((ivk, None))
    } else {
        let k = UnifiedFullViewingKey::decode(p, key).map_err(|e| e.to_string())?;
        let fvk = k.orchard().ok_or("viewing key has no Orchard component")?;
        Ok((fvk.to_ivk(Scope::External), Some(fvk.to_ovk(Scope::External))))
    }
}

fn uivk<P: Parameters>(p: &P, ufvk: &str) -> Result<(), String> {
    let k = UnifiedFullViewingKey::decode(p, ufvk).map_err(|e| e.to_string())?;
    println!("{}", k.to_unified_incoming_viewing_key().encode(p).map_err(|e| e.to_string())?);
    Ok(())
}

fn decrypt<P: Parameters>(p: &P, key: &str) -> Result<(), String> {
    let (ivk, ovk) = keys(p, key)?;
    let pivk = PreparedIncomingViewingKey::new(&ivk);
    let mut out = io::stdout().lock();
    for line in io::stdin().lock().lines() {
        let line = line.map_err(|e| e.to_string())?;
        if line.trim().is_empty() {
            continue;
        }
        let v: serde_json::Value = serde_json::from_str(&line).map_err(|e| e.to_string())?;
        let raw = hex::decode(v["hex"].as_str().ok_or("missing hex")?).map_err(|e| e.to_string())?;
        // v5 transactions carry their own consensus branch id; the argument only matters for older ones.
        let tx = Transaction::read(&raw[..], BranchId::Nu5).map_err(|e| format!("tx parse: {e}"))?;
        let Some(bundle) = tx.orchard_bundle() else { continue };
        for (i, action) in bundle.actions().iter().enumerate() {
            let domain = OrchardDomain::for_action(action);
            if let Some((note, _addr, memo)) = try_note_decryption(&domain, &pivk, action) {
                let rec = serde_json::json!({"direction": "in", "txid": v["txid"], "height": v["height"], "action": i,
                    "value_zat": note.value().inner(), "memo_hex": hex::encode(memo)});
                writeln!(out, "{rec}").map_err(|e| e.to_string())?;
            }
            if let Some(ovk) = &ovk {
                let enc = action.encrypted_note();
                if let Some((note, addr, memo)) =
                    try_output_recovery_with_ovk(&domain, ovk, action, action.cv_net(), &enc.out_ciphertext)
                {
                    let ua = UnifiedAddress::from_receivers(Some(addr), None, None, None, None)
                        .map(|ua| ua.encode(p))
                        .unwrap_or_default();
                    let rec = serde_json::json!({"direction": "out", "txid": v["txid"], "height": v["height"], "action": i,
                        "value_zat": note.value().inner(), "recipient": ua, "memo_hex": hex::encode(memo)});
                    writeln!(out, "{rec}").map_err(|e| e.to_string())?;
                }
            }
        }
    }
    Ok(())
}

fn run<P: Parameters>(p: &P, cmd: &str, key: &str) -> Result<(), String> {
    match cmd {
        "uivk" => uivk(p, key),
        "decrypt" => decrypt(p, key),
        _ => Err(format!("unknown command {cmd}")),
    }
}

fn main() {
    let args: Vec<String> = std::env::args().collect();
    let res = if args.len() != 4 {
        Err("usage: clubvote-audit uivk|decrypt <regtest|test|main> <key>".to_string())
    } else {
        match args[2].as_str() {
            "regtest" => run(&regtest(), &args[1], &args[3]),
            "test" => run(&Network::TestNetwork, &args[1], &args[3]),
            "main" => run(&Network::MainNetwork, &args[1], &args[3]),
            n => Err(format!("unknown network {n}")),
        }
    };
    if let Err(e) = res {
        eprintln!("error: {e}");
        std::process::exit(1);
    }
}
