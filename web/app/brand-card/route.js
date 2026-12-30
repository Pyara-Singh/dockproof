import { ImageResponse } from "next/og";

export const dynamic = "force-static";

export function GET() {
  return new ImageResponse(
    <div style={{
      display: "flex", flexDirection: "column", justifyContent: "center",
      width: "100%", height: "100%", background: "#121412", color: "#f2efe5", padding: 96,
    }}>
      <div style={{
        display: "flex", justifyContent: "center", alignItems: "center", width: 88,
        height: 88, borderRadius: 18, background: "#c7ff4a", color: "#121412", fontSize: 34,
        fontWeight: 700,
      }}>DP</div>
      <div style={{ fontSize: 112, fontWeight: 700, letterSpacing: -6, marginTop: 28 }}>DockProof</div>
      <div style={{ fontSize: 37, color: "#c7ff4a", marginTop: 10 }}>Know exactly what’s running.</div>
    </div>,
    { width: 1200, height: 630 },
  );
}
