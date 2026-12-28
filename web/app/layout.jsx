import { headers } from "next/headers";
import "./globals.css";
export async function generateMetadata() {
    const requestHeaders = await headers();
    const host = requestHeaders.get("x-forwarded-host") ?? requestHeaders.get("host") ?? "localhost:3000";
    const protocol = requestHeaders.get("x-forwarded-proto") ?? (host.startsWith("localhost") ? "http" : "https");
    const origin = `${protocol}://${host}`;
    const title = "PR_Agent — Evidence before merge";
    const description = "A zero-trust pull request reviewer that proves changes before humans approve them.";
    return {
        metadataBase: new URL(origin),
        title,
        description,
        openGraph: {
            title,
            description,
            type: "website",
            images: [{ url: `${origin}/og.png`, width: 1730, height: 909, alt: "PR_Agent evidence chain" }],
        },
        twitter: {
            card: "summary_large_image",
            title,
            description,
            images: [`${origin}/og.png`],
        },
    };
}
export default function RootLayout({ children }) {
    return (<html lang="en">
      <body>{children}</body>
    </html>);
}
