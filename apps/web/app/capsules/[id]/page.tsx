"use client";

import { useParams } from "next/navigation";
import { CapsuleDesk } from "../../../components/CapsuleDesk";

export default function WorkspacePage() {
  const params = useParams<{ id: string }>();
  return <CapsuleDesk id={params.id} />;
}
