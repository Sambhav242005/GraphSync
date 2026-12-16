import { notFound } from "next/navigation";
import { Workspace } from "@/app/workspace";
import { fixtureProjects } from "@/lib/fixtures";
import { projectIdPattern } from "@/lib/workspace";

export const dynamic = "force-dynamic";

export default async function CapabilitiesPage({ params }: { params: Promise<{ id: string }> }) {
  const { id } = await params;
  if (!projectIdPattern.test(id) || fixtureProjects().length) notFound();
  return <Workspace key={id} projectId={id.toLowerCase()} view="capabilities" />;
}
