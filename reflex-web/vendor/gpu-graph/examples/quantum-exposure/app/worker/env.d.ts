// The parts of the Workers runtime this Worker uses, declared here instead of
// adding @cloudflare/workers-types for three names.

interface RewriterElement {
  setAttribute(name: string, value: string): void;
  setInnerContent(content: string): void;
}

declare class HTMLRewriter {
  on(selector: string, handlers: { element(element: RewriterElement): void }): HTMLRewriter;
  transform(response: Response): Response;
}
