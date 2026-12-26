import { execFileSync } from "node:child_process";
import { readFileSync } from "node:fs";
import { freemem, totalmem } from "node:os";

export function parseMeminfo(text: string) {
  const value = (key: string) => {
    const n = new RegExp(`^${key}:\\s+(\\d+) kB$`, "m").exec(text)?.[1];
    return n === undefined ? null : Math.floor(Number(n) / 1024);
  };
  const totalMb = value("MemTotal");
  const availableMb = value("MemAvailable");
  const swapTotalMb = value("SwapTotal") ?? 0;
  return { totalMb, availableMb, swapTotalMb, swapUsedMb: Math.max(0, swapTotalMb - (value("SwapFree") ?? swapTotalMb)) };
}

/**
 * Memory macOS can hand out, from `vm_stat`: free, speculative and inactive pages. It keeps the free list small on
 * purpose, so free pages alone would make a healthy Mac look full.
 */
export function parseVmStat(text: string): number | null {
  const page = Number(/page size of (\d+) bytes/.exec(text)?.[1]);
  const pages = (name: string) => Number(new RegExp(`^Pages ${name}:\\s+(\\d+)\\.`, "m").exec(text)?.[1]);
  const available = pages("free") + pages("inactive") + (pages("speculative") || 0);
  return page && Number.isFinite(available) ? Math.floor((available * page) / 1048576) : null;
}

/** The tightest cgroup memory limit (v2, or the v1 memory controller) on this process or any parent group, and what is left under it. Node reads only its own group. */
export function cgroupMemory(self: string, read: (file: string) => string = (f) => readFileSync(f, "utf8")) {
  const v1 = /^\d+:(?:[^:]*,)?memory(?:,[^:]*)?:(\/.*)$/m.exec(self)?.[1];
  const [root, limit, usage, reclaimable] = v1 ? ["/sys/fs/cgroup/memory", "memory.limit_in_bytes", "memory.usage_in_bytes", /^total_inactive_file (\d+)$/m] as const : ["/sys/fs/cgroup", "memory.max", "memory.current", /^inactive_file (\d+)$/m] as const;
  let path = v1 ?? /^0::(\/.*)$/m.exec(self)?.[1];
  let totalMb = Infinity;
  let availableMb = Infinity;
  while (path && path !== "/") {
    try {
      const max = Number(read(`${root}${path}/${limit}`));
      if (Number.isFinite(max)) {
        const used = Number(read(`${root}${path}/${usage}`));
        const cache = Number(reclaimable.exec(read(`${root}${path}/memory.stat`))?.[1] ?? 0);
        totalMb = Math.min(totalMb, Math.floor(max / 1048576));
        availableMb = Math.min(availableMb, Math.max(0, Math.floor((max - used + cache) / 1048576)));
      }
    } catch { /* no limit readable at this level */ }
    path = path.slice(0, path.lastIndexOf("/"));
  }
  return { totalMb, availableMb };
}

/** Also respect a container's physical-memory limit; swap limits are not RAM. */
export function memorySnapshot() {
  let snapshot = { totalMb: Math.floor(totalmem() / 1048576), availableMb: null as number | null, swapTotalMb: 0, swapUsedMb: 0 };
  if (process.platform === "linux") {
    try {
      const m = parseMeminfo(readFileSync("/proc/meminfo", "utf8"));
      snapshot = { ...m, totalMb: m.totalMb ?? snapshot.totalMb };
    } catch { /* missing telemetry remains unknown, never total memory */ }
    try {
      const group = cgroupMemory(readFileSync("/proc/self/cgroup", "utf8"));
      snapshot.totalMb = Math.min(snapshot.totalMb, group.totalMb);
      if (snapshot.availableMb !== null) snapshot.availableMb = Math.min(snapshot.availableMb, group.availableMb);
    } catch { /* no cgroups */ }
    const constrained = process.constrainedMemory?.();
    const available = process.availableMemory?.();
    if (constrained && constrained > 0 && constrained < snapshot.totalMb * 1048576) {
      snapshot.totalMb = Math.floor(constrained / 1048576);
      if (available !== undefined && snapshot.availableMb !== null) snapshot.availableMb = Math.min(snapshot.availableMb, Math.floor(available / 1048576));
    }
  } else if (process.platform === "darwin") {
    try { snapshot.availableMb = parseVmStat(execFileSync("vm_stat", { encoding: "utf8", timeout: 2000 })); } catch { /* unknown */ }
  } else snapshot.availableMb = Math.floor(freemem() / 1048576);
  return snapshot;
}
