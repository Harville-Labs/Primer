/**
 * A service's answer as the type its OpenAPI schema gives it.
 *
 * Nothing checks the shape here. Primer's services and this app ship in one
 * release, and the types are generated from the services' own schemas.
 */
export async function readBody<T>(response: Response): Promise<T> {
  return (await response.json()) as T;
}
