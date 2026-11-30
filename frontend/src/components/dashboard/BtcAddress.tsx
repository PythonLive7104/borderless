import { useState } from "react";
import type { ReactNode } from "react";
import { QRCodeSVG } from "qrcode.react";

/** The "send your Bitcoin" view: a QR, a copyable address, and the awaiting-
 *  confirmation note. Shared by the plan and private-domain BTC flows — an admin
 *  confirms the coins arrived and the thing bought is granted then, never before.
 *
 *  `bitcoin:<address>` is the BIP-21 URI wallets expect, so a scan opens the
 *  wallet pre-filled rather than dropping the user on a raw string to paste. The
 *  white quiet-zone padding around the code is required for scanners to read it. */
export default function BtcAddress({ address, amountUsd, description, onRefresh, refreshing }: {
  address: string;
  amountUsd: string;
  description?: ReactNode;
  onRefresh?: () => void;
  refreshing?: boolean;
}) {
  const [copied, setCopied] = useState(false);
  async function copy() {
    try {
      await navigator.clipboard.writeText(address);
      setCopied(true);
      setTimeout(() => setCopied(false), 1500);
    } catch { /* the address is selectable anyway */ }
  }
  return (
    <div className="space-y-4">
      {description && <p className="text-sm text-fg-muted">{description}</p>}
      <div className="flex justify-center">
        <div className="rounded-xl bg-white p-3">
          <QRCodeSVG value={`bitcoin:${address}`} size={176} level="M" aria-label="Bitcoin address QR code" />
        </div>
      </div>
      <div className="rounded-lg bg-bg-soft p-3">
        <div className="text-xs font-semibold text-fg-dim">Or copy the address</div>
        <button onClick={copy}
          className="mt-1 w-full break-all rounded bg-white px-2 py-1.5 text-left font-mono text-xs hover:ring-1 hover:ring-amber-500/40">
          {address} {copied && <span className="text-emerald-600">✓ copied</span>}
        </button>
      </div>
      <div className="flex items-center gap-2 rounded-lg bg-amber-500/10 px-3 py-2 text-xs text-amber-800">
        <span className="h-1.5 w-1.5 shrink-0 animate-pulse rounded-full bg-amber-500" />
        <span>Send <b>${amountUsd}</b> in Bitcoin. Awaiting confirmation — nothing else for you to do; you can leave this page.</span>
      </div>
      {onRefresh && (
        <button onClick={onRefresh} disabled={refreshing}
          className="text-xs font-semibold text-brand hover:underline disabled:opacity-60">
          {refreshing ? "Checking…" : "Refresh status"}
        </button>
      )}
    </div>
  );
}
