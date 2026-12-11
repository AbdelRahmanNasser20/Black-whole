import { proxyToCrm } from "@server/proxy";

export const dynamic = "force-dynamic";

type Ctx = { params: { path: string[] } };

async function handle(req: Request, { params }: Ctx): Promise<Response> {
  return proxyToCrm(req, params.path ?? []);
}

export const GET = handle;
export const POST = handle;
export const PUT = handle;
export const PATCH = handle;
export const DELETE = handle;
