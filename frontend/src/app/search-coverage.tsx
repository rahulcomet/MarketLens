import { Fragment, useCallback, useState } from "react";

import type { SearchBrief } from "../lib/types";

const widgetAttributes: Record<string, string[]> = {
  a: ["class", "href", "rel", "target"],
  circle: ["cx", "cy", "r", "fill"],
  div: ["class"],
  path: ["d", "fill", "fill-rule", "clip-rule"],
  span: ["class"],
  style: [],
  svg: ["class", "viewbox", "fill", "height", "width", "xmlns", "aria-hidden"],
};

const styleFunctions = new Set(["calc", "linear-gradient", "rgb", "rgba", "translate", "translatex", "translatey", "var"]);

function isGoogleSuggestionLink(href: string) {
  try {
    const url = new URL(href);
    if (url.protocol !== "https:" || url.username || url.password || url.port) return false;
    return (url.hostname === "www.google.com" && url.pathname === "/search") ||
      (url.hostname === "vertexaisearch.cloud.google.com" && url.pathname.startsWith("/grounding-api-redirect/"));
  } catch {
    return false;
  }
}

function isSelfContainedStyle(css: string) {
  const rules = css.replace(/\/\*[\s\S]*?\*\//g, "");
  if (/[\\]/.test(rules)) return false;
  return [...rules.matchAll(/@([\w-]+)/g)].every((match) => match[1].toLowerCase() === "media") &&
    [...rules.matchAll(/([\w-]+)\(/g)].every((match) => styleFunctions.has(match[1].toLowerCase()));
}

function googleSuggestions(html: string) {
  if (html.length > 64000) return null;
  const template = document.createElement("template");
  template.innerHTML = html;
  if (!template.content.querySelector("a[href]")) return null;

  for (const element of Array.from(template.content.querySelectorAll("*"))) {
    const tag = element.localName;
    if (!Object.hasOwn(widgetAttributes, tag)) return null;
    const attributes = widgetAttributes[tag];
    for (const attribute of Array.from(element.attributes)) {
      const name = attribute.name.toLowerCase();
      if (!attributes.includes(name)) return null;
      if (name === "href" && !isGoogleSuggestionLink(attribute.value)) return null;
      if (name === "target" && !["_blank", "_self"].includes(attribute.value)) return null;
      if (name === "fill" && !/^(?:none|currentcolor|#[0-9a-f]{3,8})$/i.test(attribute.value)) return null;
    }
    if (tag === "style" && !isSelfContainedStyle(element.textContent || "")) return null;
  }
  return template.content;
}

function GroundedAnswer({ paragraphs, html }: { paragraphs: SearchBrief["paragraphs"]; html: string }) {
  const [widgetStatus, setWidgetStatus] = useState<"pending" | "ready" | "invalid">("pending");
  const mountWidget = useCallback((element: HTMLDivElement | null) => {
    if (!element) return;
    const fragment = googleSuggestions(html);
    if (!fragment) {
      setWidgetStatus("invalid");
      return;
    }
    // Keep Google's widget and its styles together, scoped to this response.
    const shadow = element.shadowRoot ?? element.attachShadow({ mode: "open" });
    shadow.replaceChildren(fragment);
    setWidgetStatus("ready");
    return () => shadow.replaceChildren();
  }, [html]);

  return (
    <>
      {widgetStatus === "ready" ? (
        <div className="search-answer">
          {paragraphs.map((paragraph, index) => (
            <p className="summary" key={index}>
              {paragraph.map((segment, segmentIndex) => (
                <Fragment key={segmentIndex}>
                  {segment.text}
                  {segment.sources.map((source) => (
                    <a className="search-citation" href={source.url} key={source.number}
                      target="_blank" rel="noreferrer" aria-label={`Source ${source.number}, ${source.title}`}>
                      [{source.number}]
                    </a>
                  ))}
                </Fragment>
              ))}
            </p>
          ))}
        </div>
      ) : null}
      {widgetStatus === "invalid" ? <p className="summary">Google Search news is temporarily unavailable.</p> : null}
      <div className="search-suggestions" ref={mountWidget} hidden={widgetStatus === "invalid"} />
    </>
  );
}

export function SearchCoverage({ brief, onWiden }: { brief: SearchBrief; onWiden: () => void }) {
  if (brief.status === "ambiguous") {
    return <p className="summary">Try an exchange-qualified ticker, such as NASDAQ:NVDA.</p>;
  }
  if (brief.status === "ready" && brief.search_suggestions_html) {
    return <GroundedAnswer paragraphs={brief.paragraphs} html={brief.search_suggestions_html} />;
  }
  if (!brief.cutoff_at) return <p className="summary">No cited coverage could be sourced for this ticker.</p>;
  return (
    <div className="news-list">
      <p className="summary">MarketLens couldn’t verify a cited brief for this window.</p>
      <div><button className="range" type="button" onClick={onWiden}>Include older coverage</button></div>
    </div>
  );
}
