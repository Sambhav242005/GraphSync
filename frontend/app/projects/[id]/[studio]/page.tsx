import { notFound } from "next/navigation";
import { Workspace } from "@/app/workspace";
import { fixtureProjects } from "@/lib/fixtures";
import { projectIdPattern } from "@/lib/workspace";

export const dynamic = "force-dynamic";

export default async function StudioPage({ params, searchParams }: {
  params: Promise<{ id: string; studio: string }>;
  searchParams: Promise<{ ref?: string }>;
}) {
  const { id, studio } = await params;
  const { ref } = await searchParams;
  if (!projectIdPattern.test(id) || fixtureProjects().length ||
      (studio !== "feature-map" && studio !== "changes" && studio !== "map" && studio !== "ask" && studio !== "models")) notFound();
  return <Workspace projectId={id.toLowerCase()} view={studio} initialRef={ref} />;
}
