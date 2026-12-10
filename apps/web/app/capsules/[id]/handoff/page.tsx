"use client";

import { useParams } from "next/navigation";
import { CapsuleDesk } from "../../../../components/CapsuleDesk";

// 인계 카드와 원인 확정은 작업공간의 마지막 단계로 합쳤다. 예전 주소로 오면 그 단계를 연다.
export default function HandoffPage() {
  const params = useParams<{ id: string }>();
  return <CapsuleDesk id={params.id} initialStep="handoff" />;
}
