# Equal-payload comparison, first milestone

Run from the MeshPay checkout on an idle emulation host. Keep the mounted Windows archive online. Preview all 60 manifests without launching a network using

```bash
/usr/bin/python3 -m meshpay.experiments.mobility.icdcs_three --suite baseline --include-pilots
```

Launch and plot with `bash scripts/run_icdcs_three.sh`. Interactive sudo starts the runner. Figures run under the invoking user. To inspect pilots separately, use `sudo /usr/bin/python3 -m meshpay.experiments.mobility.icdcs_three --suite pilot --run` first. The launcher checks prior results and resumes. Do not edit the source during a campaign.

The pilot seeds 30–32 cover 128 KiB, 16 KiB and K=2. Seed 30 also checks three silent validators. The baseline uses 128 KiB, no slot cap, K=64, requester-relative expiry, equal committee weights and seeds 20–29. Each of three algorithms gets one run per seed. Reference pilots require timely certification. Genuine zero outcomes in baseline or stress cells remain in the denominator. The pilot and baseline occupy at least 185 minutes before setup and audit. No mobility or joint fault sweeps are launched.

## RAPID-D specification

This is a deadline adaptation of Balasubramanian et al., SIGCOMM 2007, with group destinations. A node estimates direct encounter rate from intervals between first exchanges of sessions. Continuous rounds update inventories without adding encounters. Peer summaries carry direct rates, destination backlog and a rotating vector of up to 256 live delivery acknowledgments. The last inventory seen from each neighbor provides its replica estimates. There is no global replica oracle or multi-hop meeting matrix. Queue adjustment divides the direct rate by one plus the number of full mean nonempty outbound batches in the peer's advertised destination backlog. Initially use the configured exchange budget. Local retention uses the direct rate. Rates for unseen pairs start at zero.

For remaining lifetime t, aggregate estimated carrier rate r and candidate effective rate x, marginal expected delivery is exp(-rt)(1-exp(-xt)). Sum over unacknowledged group destinations, divide by payload bytes, prefer direct deliveries and break ties oldest first. Evict the smallest local marginal contribution per byte, including the arrival. This approximates the published queue model. Neither ballots nor quorum deficits drive this comparator. The delivery advertisements assume honest evidence in this study.

All policies debit encoded summary length plus estimated bundle bytes (payload plus 512 per item) from the 256 KiB exchange allowance. This is an approximate data selection budget. Receipt framing, radio overhead and process memory are separate. The byte ceiling covers stored serialized payload only. The output tracks summary, routing and attempted payload bytes separately. Routing bytes are part of summaries. Interface TX is the sum of last minus first counters per interface.

## Evidence

Linux scratch and indexes live in results/icdcs27/three-protocol-v1. Windows archives live under /mnt/windows/MeshPay-ICDCS2027/three-protocol-v1. The runner compares every archived regular file to its SHA-256 digest, indexes the archive and verifies its checksum before reclaiming that newly generated scratch cell. Incomplete runs stop execution and remain for inspection. Use fresh --out and --archive-root paths after a revision. The two GiB reserve and pilot-based projections are preflight checks, not a filesystem quota.

The paper's figures/three-protocol-v1 directory receives baseline.pdf, rows.tex, baseline.csv and by_seed.csv after all 30 matched runs. Review before replacing the slot-study figures. Intervals use 20,000 seed bootstrap draws with seed 42. A zero denominator produces undefined cost.

## Unattended laptop run

From the checkout use `bash scripts/start_icdcs_unattended.sh` as the laptop owner. Enter sudo credentials in the local terminal. This starts a transient system service for the current boot, independent of the terminal. Do not run the foreground launcher simultaneously. Keep the laptop on AC with unobstructed ventilation. Check `systemd-inhibit --list | grep 'MeshPay ICDCS'` before closing the lid. The inhibitor covers lid handling, idle and sleep while the process is alive. It releases on exit, including during a restart delay. It cannot prevent forced suspension, power loss or hardware shutdown.

- Follow progress with `sudo journalctl -fu meshpay-icdcs.service`. Ctrl+C leaves the job running.
- Check `systemctl status meshpay-icdcs.service`. After the transient unit unloads, check the journal for the completion message.
- Stop with `sudo systemctl stop meshpay-icdcs.service`. Restart after a reboot or manual stop with the same launch command. No login policy changes or boot services are installed.

A 3 GiB MemAvailable check runs before each cell and polls once a minute when low. AC is checked at startup and between runs. The service uses MemoryHigh=5G, MemoryMax=7G and MemorySwapMax=512M. OOMPolicy=kill and KillMode=control-group terminate remaining service processes after an OOM or worker failure. A nonzero worker exit, 15-minute timeout or process crash triggers a restart after two minutes. Eight starts per hour and five interrupted attempts per cell limit crash loops. Memory pressure may affect experiment timing. Use the journal and interrupted records during review.

The runner verifies indexed archives on resume. It moves incomplete attempts into interrupted/<suite> and preserves partial archives under timestamped names. A validated measurement resumes archival without rerunning. Failed validation, evidence or source mismatches, lost AC, a missing mount or exhausted disk reserve stop the campaign for investigation. Use a fresh campaign path after correcting invalid scientific inputs. No blanket Mininet cleanup or swap changes are performed.
