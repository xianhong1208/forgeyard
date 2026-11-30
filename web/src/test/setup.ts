// Every UI test run (`npm test` and `npm run test:jitter`) starts here.
import { configure } from "@testing-library/react";

// findBy… and waitFor give up after this long. Testing Library's default of 1 s is an upper bound on how long a
// page takes to render its data, and a busy machine took longer (FY-WEB-361 on two loaded cores): a passing test
// returns as soon as the element is there, so only a failing one waits the 5 s.
configure({ asyncUtilTimeout: 5000 });
