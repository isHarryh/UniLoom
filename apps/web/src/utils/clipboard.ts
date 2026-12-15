import { ElMessage } from "element-plus";

export async function copyTextWithToast(value: string, successMessage: string, errorMessage: string): Promise<void> {
  try {
    await navigator.clipboard.writeText(value);
    ElMessage.success(successMessage);
  } catch {
    ElMessage.error(errorMessage);
  }
}
