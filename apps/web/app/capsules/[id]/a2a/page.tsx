"use client";

import { useParams } from "next/navigation";
import { CapsuleDesk } from "../../../../components/CapsuleDesk";

// A2A는 재현 단계 안으로 합쳤다. 예전 주소로 오면 그 단계를 연다.
export default function A2APage() {
  const params = useParams<{ id: string }>();
  return <CapsuleDesk id={params.id} initialStep="reproduce" />;
}
