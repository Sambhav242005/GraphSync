import { Workspace } from "@/app/workspace";
import { fixtureProjects } from "@/lib/fixtures";

export const dynamic = "force-dynamic";

export default function ProjectsPage() {
  const fixtures = fixtureProjects();
  return <Workspace fixtures={fixtures.length ? fixtures : undefined} />;
}
