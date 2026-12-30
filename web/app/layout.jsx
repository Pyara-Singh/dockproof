import { headers } from "next/headers";
import "./globals.css";
export async function generateMetadata() {
    const requestHeaders = await headers();
    const host = requestHeaders.get("x-forwarded-host") ?? requestHeaders.get("host") ?? "localhost:3000";
    const protocol = requestHeaders.get("x-forwarded-proto") ?? (host.startsWith("localhost") ? "http" : "https");
    const origin = `${protocol}://${host}`;
    const title = "DockProof";
    const description = "Review pull requests, preview builds, and verify the exact image running in staging.";
    return {
        metadataBase: new URL(origin),
        title,
        description,
        openGraph: {
            title,
            description,
            type: "website",
            images: [{ url: `${origin}/brand-card`, width: 1200, height: 630, alt: "DockProof" }],
        },
        twitter: {
            card: "summary_large_image",
            title,
            description,
            images: [`${origin}/brand-card`],
        },
    };
}
export default function RootLayout({ children }) {
    return (<html lang="en">
      <body>{children}</body>
    </html>);
}
