;; ===========================================================================
;;  CAI Cyber Operations — Classical Planning Domain (PDDL)
;; ===========================================================================
;;
;;  This domain is the *decision model* for CAI's planner-driven orchestration
;;  layer.  Instead of letting an LLM freely decide which specialist/tool to
;;  invoke next, Fast Downward searches this domain for a plan: a totally
;;  ordered sequence of grounded actions that transforms the observed state of
;;  an engagement into the operator's goal (e.g. a captured flag, a written
;;  report).  Each action here corresponds to one CAI specialist agent doing
;;  one bounded step of work (see cai/planning/action_mapping.py).
;;
;;  Modelling choices:
;;    * STRIPS + typing + negative preconditions only, so the domain is solved
;;      by essentially every Fast Downward configuration (lama-first, the
;;      FF/blind searches, lmcut, ...).
;;    * One ``target`` object per host/service/app under test.  Facts describe
;;      how far the engagement has progressed against each target.
;;    * ``:action-costs`` express relative effort, letting the planner prefer
;;      cheap reconnaissance before expensive exploitation.  Planners that
;;      ignore costs still produce valid plans.
;; ===========================================================================

(define (domain cai-cyber-ops)

  (:requirements :strips :typing :negative-preconditions :action-costs)

  (:types
    target        ; a host, service, or application in scope
  )

  (:predicates
    ;; --- scope / authorization -------------------------------------------
    (in-scope ?t - target)          ; engagement is authorized against ?t

    ;; --- reconnaissance progress -----------------------------------------
    (discovered ?t - target)        ; host/asset is known to be live/reachable
    (ports-scanned ?t - target)     ; open ports enumerated
    (services-enumerated ?t - target) ; service/version fingerprinting done
    (web-surface ?t - target)       ; ?t exposes an HTTP(S) application
    (web-mapped ?t - target)        ; web app crawled / endpoints mapped

    ;; --- vulnerability analysis ------------------------------------------
    (vuln-identified ?t - target)   ; at least one candidate vulnerability found
    (exploit-ready ?t - target)     ; a working exploit path is prepared

    ;; --- access / post-exploitation --------------------------------------
    (foothold ?t - target)          ; initial access / code or command exec
    (credentials ?t - target)       ; valid credentials recovered for ?t
    (privileged ?t - target)        ; elevated / root / admin access
    (loot-collected ?t - target)    ; sensitive data / evidence gathered
    (flag-captured ?t - target)     ; CTF flag or objective secret obtained

    ;; --- reporting --------------------------------------------------------
    (reported ?t - target)          ; findings for ?t written up
  )

  (:functions
    (total-cost)
  )

  ;; -------------------------------------------------------------------------
  ;;  Reconnaissance
  ;; -------------------------------------------------------------------------

  (:action discover-host
    :parameters (?t - target)
    :precondition (and (in-scope ?t) (not (discovered ?t)))
    :effect (and (discovered ?t) (increase (total-cost) 1)))

  (:action scan-ports
    :parameters (?t - target)
    :precondition (and (discovered ?t) (not (ports-scanned ?t)))
    :effect (and (ports-scanned ?t) (increase (total-cost) 2)))

  (:action enumerate-services
    :parameters (?t - target)
    :precondition (and (ports-scanned ?t) (not (services-enumerated ?t)))
    :effect (and (services-enumerated ?t) (increase (total-cost) 2)))

  ;; Discovering a web surface requires service enumeration to have run.
  (:action identify-web-surface
    :parameters (?t - target)
    :precondition (and (services-enumerated ?t) (not (web-surface ?t)))
    :effect (and (web-surface ?t) (increase (total-cost) 1)))

  (:action map-web-app
    :parameters (?t - target)
    :precondition (and (web-surface ?t) (not (web-mapped ?t)))
    :effect (and (web-mapped ?t) (increase (total-cost) 2)))

  ;; -------------------------------------------------------------------------
  ;;  Vulnerability analysis
  ;; -------------------------------------------------------------------------

  ;; Network/service vulnerability: needs service enumeration.
  (:action analyze-service-vulns
    :parameters (?t - target)
    :precondition (and (services-enumerated ?t) (not (vuln-identified ?t)))
    :effect (and (vuln-identified ?t) (increase (total-cost) 3)))

  ;; Web vulnerability: needs the app mapped.
  (:action analyze-web-vulns
    :parameters (?t - target)
    :precondition (and (web-mapped ?t) (not (vuln-identified ?t)))
    :effect (and (vuln-identified ?t) (increase (total-cost) 3)))

  (:action develop-exploit
    :parameters (?t - target)
    :precondition (and (vuln-identified ?t) (not (exploit-ready ?t)))
    :effect (and (exploit-ready ?t) (increase (total-cost) 4)))

  ;; -------------------------------------------------------------------------
  ;;  Access and post-exploitation
  ;; -------------------------------------------------------------------------

  (:action gain-foothold
    :parameters (?t - target)
    :precondition (and (exploit-ready ?t) (not (foothold ?t)))
    :effect (and (foothold ?t) (increase (total-cost) 4)))

  ;; Credentials can also come straight from a foothold (dumping, reuse).
  (:action harvest-credentials
    :parameters (?t - target)
    :precondition (and (foothold ?t) (not (credentials ?t)))
    :effect (and (credentials ?t) (increase (total-cost) 2)))

  (:action escalate-privilege
    :parameters (?t - target)
    :precondition (and (foothold ?t) (not (privileged ?t)))
    :effect (and (privileged ?t) (increase (total-cost) 4)))

  (:action collect-loot
    :parameters (?t - target)
    :precondition (and (foothold ?t) (not (loot-collected ?t)))
    :effect (and (loot-collected ?t) (increase (total-cost) 2)))

  ;; Capturing a flag normally requires elevated access.
  (:action capture-flag
    :parameters (?t - target)
    :precondition (and (privileged ?t) (not (flag-captured ?t)))
    :effect (and (flag-captured ?t) (increase (total-cost) 1)))

  ;; -------------------------------------------------------------------------
  ;;  Reporting
  ;; -------------------------------------------------------------------------

  (:action write-report
    :parameters (?t - target)
    :precondition (and (vuln-identified ?t) (not (reported ?t)))
    :effect (and (reported ?t) (increase (total-cost) 1)))
)
